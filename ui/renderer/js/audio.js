// Microphone capture, speech playback queue, and the live levels that drive the reactor.
const BINS = 64;
// Streamed speech waits this long before it starts, so a late chunk is not heard as a break.
const LEAD = 0.2;
const REBUFFER = 0.4; // after a break, hold more: a line that was late once is often late again

export function createAudio({ onFrame, onMicLost, onPlayingChange, onDrained }) {
  let ctx = null;
  let workletReady = null;
  let mic = null; // { stream, source, node, analyser }
  let micGeneration = 0;

  let outAnalyser = null;
  let queue = [];
  let playing = false;
  let generation = 0;
  let current = null; // stops whatever is sounding now
  let synthetic = null; // envelope used for the system voice, which cannot be analysed

  let live = new Set(); // streamed speech chunks still sounding
  let liveAt = 0; // when the next chunk should start
  let liveEnded = true;

  const spectrum = new Uint8Array(BINS);
  const wave = new Float32Array(512);

  function context() {
    if (!ctx) {
      ctx = new AudioContext({ latencyHint: 'interactive' });
      outAnalyser = makeAnalyser();
      outAnalyser.connect(ctx.destination);
    }
    if (ctx.state === 'suspended') ctx.resume().catch(() => {});
    return ctx;
  }

  function makeAnalyser() {
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 512;
    analyser.smoothingTimeConstant = 0.72;
    return analyser;
  }

  async function startMic() {
    const mine = ++micGeneration;
    closeMic();
    const audio = context();
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    const release = () => stream.getTracks().forEach((t) => t.stop());
    try {
      workletReady ??= audio.audioWorklet.addModule(new URL('./worklet.js', import.meta.url));
      await workletReady;
    } catch (error) {
      workletReady = null;
      release();
      throw error;
    }
    if (mine !== micGeneration) {
      release();
      return;
    }
    const source = audio.createMediaStreamSource(stream);
    const node = new AudioWorkletNode(audio, 'mic', { numberOfOutputs: 0 });
    const analyser = makeAnalyser();
    node.port.onmessage = (event) => onFrame(event.data);
    source.connect(analyser);
    source.connect(node);
    stream.getAudioTracks()[0].onended = () => { closeMic(); onMicLost(); };
    mic = { stream, source, node, analyser };
  }

  function closeMic() {
    if (!mic) return;
    mic.node.port.onmessage = null;
    mic.source.disconnect();
    mic.stream.getTracks().forEach((t) => { t.onended = null; t.stop(); });
    mic = null;
  }

  function stopMic() {
    micGeneration++;
    closeMic();
  }

  async function decode(base64) {
    try {
      const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
      return await context().decodeAudioData(bytes.buffer);
    } catch (error) {
      console.warn('Could not decode speech, using the system voice:', error.message);
      return null;
    }
  }

  function speak(text, base64) {
    queue.push({ text, buffer: base64 ? decode(base64) : null });
    if (!playing) pump();
  }

  async function pump() {
    const mine = generation;
    playing = true;
    onPlayingChange();
    while (queue.length) {
      const item = queue.shift();
      const buffer = await item.buffer;
      if (mine !== generation) return;
      if (buffer && context().state === 'running') await playBuffer(buffer);
      else await playSystem(item.text);
      if (mine !== generation) return;
    }
    playing = false;
    onPlayingChange();
    onDrained();
  }

  function playBuffer(buffer) {
    return new Promise((resolve) => {
      const source = ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(outAnalyser);
      const done = () => { clearTimeout(timer); source.onended = null; source.disconnect(); current = null; resolve(); };
      const timer = setTimeout(done, buffer.duration * 1000 + 2000);
      source.onended = done;
      current = () => { source.stop(); done(); };
      source.start();
    });
  }

  function playSystem(text) {
    if (!('speechSynthesis' in window) || !text) return Promise.resolve();
    return new Promise((resolve) => {
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.rate = 1.05;
      // an Indian voice if Windows has one; without it, the default voice
      const language = /[\u0C00-\u0C7F]/.test(text) ? 'te-IN' : /[\u0900-\u097F]/.test(text) ? 'hi-IN' : 'en-IN';
      utterance.lang = language;
      const voice = speechSynthesis.getVoices().find((v) => v.lang === language);
      if (voice) utterance.voice = voice;
      const done = () => { clearTimeout(timer); current = null; synthetic = null; resolve(); };
      // speechSynthesis sometimes never reports the end; never let the queue stick.
      const timer = setTimeout(done, 4000 + text.length * 110);
      utterance.onstart = () => { synthetic = { kick: performance.now() }; };
      utterance.onboundary = () => { if (synthetic) synthetic.kick = performance.now(); };
      utterance.onend = done;
      utterance.onerror = done;
      current = () => { speechSynthesis.cancel(); done(); };
      speechSynthesis.speak(utterance);
    });
  }

  // 24 kHz 16-bit chunks, scheduled back to back so there are no gaps.
  function speakPcm(base64) {
    const audio = context();
    const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
    const samples = new Int16Array(bytes.buffer, 0, bytes.length >> 1);
    if (!samples.length) return;
    const buffer = audio.createBuffer(1, samples.length, 24000);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < samples.length; i++) channel[i] = samples[i] / 32768;
    const source = audio.createBufferSource();
    source.buffer = buffer;
    source.connect(outAnalyser);
    // nothing left to play: either a new answer, or this one ran dry
    if (liveAt <= audio.currentTime) liveAt = audio.currentTime + (liveEnded ? LEAD : REBUFFER);
    liveEnded = false;
    source.start(liveAt);
    liveAt += buffer.duration;
    live.add(source);
    source.onended = () => { live.delete(source); source.disconnect(); settle(); };
    if (!playing) { playing = true; onPlayingChange(); }
  }

  function endSpeech() {
    liveEnded = true;
    settle();
  }

  function settle() {
    if (!liveEnded || live.size || queue.length || current || !playing) return;
    playing = false;
    onPlayingChange();
    onDrained();
  }

  function drop() {
    generation++;
    queue = [];
    for (const source of live) { source.onended = null; source.stop(); source.disconnect(); }
    live.clear();
    liveAt = 0;
    liveEnded = true;
    current?.();
    synthetic = null;
    if (playing) {
      playing = false;
      onPlayingChange();
    }
  }

  // Amplitude 0..1 plus a coarse spectrum, from the voice if Jarvis talks, else from the mic.
  function levels(now) {
    if (synthetic) {
      const since = (now - synthetic.kick) / 1000;
      const amp = 0.25 + 0.5 * Math.exp(-since * 6) + 0.1 * Math.sin(now / 63) * Math.sin(now / 131);
      for (let i = 0; i < BINS; i++) {
        spectrum[i] = 255 * amp * (0.55 + 0.45 * Math.sin(i * 0.7 + now / 90)) * (1 - i / (BINS * 1.4));
      }
      return { amp, spectrum };
    }
    const analyser = playing ? outAnalyser : mic?.analyser;
    if (!analyser) {
      spectrum.fill(0);
      return { amp: 0, spectrum };
    }
    analyser.getFloatTimeDomainData(wave);
    let square = 0;
    for (const v of wave) square += v * v;
    analyser.getByteFrequencyData(spectrum);
    return { amp: Math.min(1, Math.sqrt(square / wave.length) * 4.5), spectrum };
  }

  return {
    startMic,
    stopMic,
    speak,
    speakPcm,
    endSpeech,
    drop,
    levels,
    resume: () => { if (ctx?.state === 'suspended') ctx.resume().catch(() => {}); },
    get playing() { return playing; },
  };
}
