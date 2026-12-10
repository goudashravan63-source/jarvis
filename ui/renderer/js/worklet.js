// Mic samples at any rate in, 16 kHz int16 frames of 1280 samples (80 ms) out.
class MicProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.frame = new Int16Array(1280);
    this.length = 0;
    this.sum = 0;
    this.filled = 0;
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    for (const sample of channel) {
      // Area-weighted average over each output period (a cheap anti-alias filter).
      let left = 1;
      while (left > 1e-9) {
        const take = Math.min(left, this.ratio - this.filled);
        this.sum += sample * take;
        this.filled += take;
        left -= take;
        if (this.filled >= this.ratio - 1e-9) this.push(this.sum / this.ratio);
      }
    }
    return true;
  }

  push(value) {
    const v = Math.max(-1, Math.min(1, value));
    this.frame[this.length++] = v < 0 ? v * 32768 : v * 32767;
    this.sum = 0;
    this.filled = 0;
    if (this.length === this.frame.length) {
      this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
      this.frame = new Int16Array(1280);
      this.length = 0;
    }
  }
}

registerProcessor('mic', MicProcessor);
