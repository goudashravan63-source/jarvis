// The reactor: one full-window fragment shader, centred on the #core button.
const VERTEX = `#version 300 es
void main() {
  vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;

const FRAGMENT = `#version 300 es
precision highp float;
uniform vec2 uCenter;
uniform float uRadius, uTime, uSpin, uAmp, uAlert, uPower;
uniform vec4 uMode;            // idle, listening, thinking, speaking
uniform sampler2D uSpec;
out vec4 outColor;

const float TAU = 6.28318530718;
const vec3 ICE = vec3(0.49, 0.89, 1.0);
const vec3 ARC = vec3(0.14, 0.41, 1.0);
const vec3 AMBER = vec3(1.0, 0.70, 0.28);
const vec3 ABYSS = vec3(0.0196, 0.0275, 0.051);

float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
}
float fbm(vec2 p) {
  float v = 0.0, a = 0.5;
  for (int i = 0; i < 5; i++) { v += a * noise(p); p = mat2(1.6, 1.2, -1.2, 1.6) * p; a *= 0.5; }
  return v;
}
mat2 rot(float a) { float c = cos(a), s = sin(a); return mat2(c, -s, s, c); }

// crisp ring of half-width w around radius r0
float ring(float r, float r0, float w, float px) { return 1.0 - smoothstep(w - px, w + px, abs(r - r0)); }
float glow(float d, float k) { return k / (k + d * d); }
// anti-aliased arc mask: the share of a turn that is lit
float arc(float turn, float len, float soft) {
  float t = fract(turn);
  return smoothstep(0.0, soft, t) * (1.0 - smoothstep(len, len + soft, t));
}
float spec(float x) { return texture(uSpec, vec2(clamp(x, 0.0, 1.0) * 0.72 + 0.008, 0.5)).r; }

void main() {
  vec2 p = (gl_FragCoord.xy - uCenter) / uRadius;
  float px = 1.2 / uRadius;
  float r = length(p);
  float a = atan(p.y, p.x);
  float turn = a / TAU + 0.5;
  float listen = uMode.y, think = uMode.z, speak = uMode.w;
  float amp = uAmp;
  vec3 hot = mix(ICE, AMBER, uAlert);
  vec3 deep = mix(ARC, vec3(0.85, 0.36, 0.06), uAlert);
  vec3 col = vec3(0.0);

  // ambient halo spilling into the room
  col += deep * exp(-r * 2.1) * (0.20 + 0.25 * amp + 0.08 * speak);
  col += deep * 0.045 * exp(-r * 0.75);
  // bloom off the coils and heart, plus a thin lens streak through the centre
  col += deep * exp(-pow((r - 0.58) / 0.17, 2.0)) * (0.10 + 0.16 * amp + 0.05 * think);
  col += hot * exp(-r * r * 7.0) * (0.10 + 0.22 * amp);
  col += mix(deep, hot, 0.4) * exp(-abs(p.y) * 55.0) * exp(-abs(p.x) * 1.7) * (0.12 + 0.55 * amp);

  if (r < 2.4) {
    // ---- plasma heart ----
    float breathe = 0.5 + 0.5 * sin(uTime * 1.4);
    float heart = 0.30 + 0.012 * breathe + 0.055 * amp * (speak + listen * 0.6);
    if (r < heart + 0.12) {
      vec2 q = rot(uSpin * 0.9 - r * (3.0 + 5.0 * think)) * p;
      float n = fbm(q * 7.0 + vec2(0.0, uTime * 0.35));
      float n2 = fbm(q * 12.0 - vec2(uTime * 0.5, 0.0) + n * 2.0);
      float body = 1.0 - smoothstep(heart - 0.07, heart + 0.015, r);
      float veins = pow(1.0 - abs(n2 * 2.0 - 1.0), 5.0);
      col += body * (deep * (0.15 + 0.75 * n) + hot * veins * (0.40 + 0.75 * amp));
      col += vec3(1.0) * exp(-r * r * (105.0 - 50.0 * amp)) * (0.85 + 0.5 * amp);
      col += hot * exp(-r * r * 26.0) * (0.28 + 0.35 * amp);
    }
    col += hot * glow(r - heart, 0.00006) * (0.55 + 0.5 * amp);
    col += hot * glow(r - 0.385, 0.000012) * 0.55;

    // inner shutter: fine radial slats
    float slats = smoothstep(0.35, 0.85, 0.5 + 0.5 * sin((a - uSpin * 0.5) * 48.0));
    col += deep * ring(r, 0.425, 0.022, px) * (0.18 + 0.7 * slats);

    // ---- ten coils ----
    float seg = (a + uSpin * 0.22) / TAU * 10.0;
    float id = mod(floor(seg), 10.0);
    float f = abs(fract(seg) - 0.5);                     // 0 centre .. 0.5 edge
    float arcPx = px * 10.0 / (TAU * max(r, 0.2));
    float inSeg = 1.0 - smoothstep(0.385 - arcPx, 0.385 + arcPx, f);
    float inBand = smoothstep(0.485 - px, 0.485 + px, r) * (1.0 - smoothstep(0.665 - px, 0.665 + px, r));
    float coil = inSeg * inBand;
    float chase = pow(0.5 + 0.5 * cos(TAU * (id / 10.0 - uTime * 0.9)), 4.0);
    float bin = spec(abs(id - 4.5) / 6.0);
    float lit = 0.20 + 0.06 * breathe
              + listen * (0.20 + 1.1 * bin)
              + think * chase * 0.95
              + speak * (0.18 + 0.7 * amp);
    float wind = smoothstep(0.1, 0.9, 0.5 + 0.5 * sin(r * 300.0));
    float edge = smoothstep(0.31, 0.385, f) + ring(r, 0.49, 0.004, px) + ring(r, 0.66, 0.004, px);
    float heat = exp(-pow((r - 0.575) / 0.05, 2.0)) * (1.0 - smoothstep(0.05, 0.36, f));
    col += coil * (deep * (0.14 + lit * 0.50) * (0.5 + 0.6 * wind) + hot * (edge * (0.18 + lit * 0.65) + heat * lit * 0.85));
    // light leaking through the gaps between coils
    col += hot * inBand * smoothstep(0.43, 0.5, f) * (0.12 + 0.35 * amp + 0.15 * think);

    col += hot * glow(r - 0.70, 0.000006) * 0.8;
    col += deep * ring(r, 0.718, 0.003, px) * 0.8;

    // ---- voice waveform ----
    float mirror = abs(fract(turn + uSpin * 0.03) * 2.0 - 1.0);   // seamless around the circle
    float s = spec(mirror);
    float s2 = spec(1.0 - mirror);
    float live = 0.35 + 0.65 * max(listen, speak);
    float w1 = 0.775 + (s * 0.15 + 0.006 * sin(a * 9.0 + uTime * 2.0)) * live;
    float w2 = 0.775 - s2 * 0.045 * live;
    col += hot * glow(r - w1, 0.000009 + 0.00001 * amp) * (0.30 + 0.9 * s + 0.4 * listen);
    col += deep * glow(r - w2, 0.000012) * (0.35 + 0.7 * s2);
    float bars = smoothstep(0.55, 0.9, 0.5 + 0.5 * sin(a * 180.0));
    col += deep * bars * smoothstep(0.765, 0.775, r) * (1.0 - smoothstep(w1 - px, w1, r)) * (0.25 + s) * max(listen, speak);

    // ---- instrument rings ----
    float t1 = turn + uSpin * 0.055;
    col += hot * ring(r, 0.945, 0.008, px) * (arc(t1, 0.19, 0.004) + arc(t1 + 0.34, 0.08, 0.004) + arc(t1 + 0.62, 0.27, 0.004)) * 0.62;
    float t2 = turn - uSpin * 0.09;
    col += deep * ring(r, 0.915, 0.0035, px) * arc(t2 * 3.0, 0.62, 0.02) * 1.1;

    float tickA = (turn + uSpin * 0.012) * 144.0;
    float major = step(mod(floor(tickA), 12.0), 0.5);
    float tickW = px * 144.0 / (TAU * max(r, 0.2));
    float tick = 1.0 - smoothstep(0.10, 0.10 + tickW, abs(fract(tickA) - 0.5));
    float len = mix(0.018, 0.045, major);
    float band = smoothstep(1.0 - px, 1.0 + px, r) * (1.0 - smoothstep(1.0 + len - px, 1.0 + len + px, r));
    col += mix(deep, hot, major) * tick * band * (0.45 + 0.3 * major);

    col += deep * ring(r, 1.09, 0.0012, px) * 0.55;
    float t3 = turn - uSpin * 0.035;
    col += hot * ring(r, 1.09, 0.006, px) * (arc(t3, 0.045, 0.003) + arc(t3 + 0.5, 0.045, 0.003)) * (0.75 + 2.0 * uAlert);

    // ---- thinking: arcing filaments and two sweeping comets ----
    if (think > 0.01 && r > 0.28 && r < 0.8) {
      for (int i = 0; i < 3; i++) {
        float fi = float(i);
        float base = uTime * (0.9 + 0.5 * fi) * (i == 1 ? -1.0 : 1.0) + fi * 2.1;
        float jag = (fbm(vec2(r * 14.0 - uTime * 9.0, fi * 7.0 + floor(uTime * 14.0))) - 0.47) * 1.1;
        float d = abs(atan(sin(a - base - jag), cos(a - base - jag))) * r;
        float fade = smoothstep(0.29, 0.36, r) * (1.0 - smoothstep(0.66, 0.74, r));
        col += (ICE * glow(d, 0.00003) + ARC * glow(d, 0.0012) * 0.35) * fade * think;
      }
    }
    if (think > 0.01) {
      float c1 = fract(turn + uTime * 0.55);
      float c2 = fract(-turn + uTime * 0.38);
      col += hot * think * glow(r - 0.855, 0.00004) * pow(c1, 7.0) * smoothstep(1.0, 0.97, c1) * 1.9;
      col += ARC * think * glow(r - 1.17, 0.00006) * pow(c2, 9.0) * smoothstep(1.0, 0.975, c2) * 2.2;
    }

    // ---- rings: inward while listening, outward while speaking ----
    for (int i = 0; i < 3; i++) {
      float ph = fract(uTime * 0.55 + float(i) / 3.0);
      col += ICE * listen * glow(r - mix(1.42, 1.1, ph), 0.000025) * sin(ph * 3.14159) * (0.2 + 0.6 * amp);
      float ph2 = fract(uTime * 0.8 + float(i) / 3.0);
      col += hot * speak * glow(r - mix(0.4, 1.7, ph2), 0.00012) * (1.0 - ph2) * (1.0 - ph2) * (0.12 + 1.0 * amp);
    }

    // ---- drifting motes ----
    for (int i = 0; i < 36; i++) {
      float fi = float(i);
      float h = hash(vec2(fi, 3.7)), h2 = hash(vec2(fi, 9.1));
      float orbit = 0.82 + 0.75 * h;
      orbit -= listen * 0.25 * fract(uTime * 0.2 + h2);
      float ang = h2 * TAU + uSpin * (0.15 + 0.5 * h) * (h2 > 0.5 ? 1.0 : -0.6);
      float d = length(p - orbit * vec2(cos(ang), sin(ang)));
      col += ICE * glow(d, 0.0000035) * (0.2 + 0.5 * h2) * (0.6 + 0.4 * sin(uTime * 2.0 + fi));
    }
    // fade the whole instrument out before the early-exit edge
    col *= 1.0 - 0.35 * smoothstep(1.9, 2.4, r);
  } else {
    col *= 0.65;
  }

  col *= uPower;
  col = 1.0 - exp(-col * 1.25);                          // soft highlight roll-off
  vec3 finalColor = ABYSS + col * (1.0 - ABYSS);
  finalColor += (hash(gl_FragCoord.xy) - 0.5) / 255.0;   // dither away banding
  outColor = vec4(finalColor, 1.0);
}`;

const MODES = { idle: 0, listening: 1, thinking: 2, speaking: 3 };
const SPIN_SPEED = [0.22, 0.45, 1.7, 0.55];

export function createCore(canvas, anchor, readLevels) {
  const gl = canvas.getContext('webgl2', { alpha: false, antialias: false });
  const state = { mode: 'idle', alert: false, online: false, paused: false };
  const fallback = () => {
    document.body.classList.add('no-gl');
    canvas.hidden = true;
    return { set: (next) => Object.assign(state, next) };
  };
  if (!gl) return fallback();

  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let uniforms;

  function compile(type, source) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
    return shader;
  }

  function init() {
    const program = gl.createProgram();
    gl.attachShader(program, compile(gl.VERTEX_SHADER, VERTEX));
    gl.attachShader(program, compile(gl.FRAGMENT_SHADER, FRAGMENT));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
    gl.useProgram(program);
    uniforms = Object.fromEntries(
      ['uCenter', 'uRadius', 'uTime', 'uSpin', 'uAmp', 'uAlert', 'uPower', 'uMode', 'uSpec']
        .map((name) => [name, gl.getUniformLocation(program, name)]),
    );
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, 64, 1, 0, gl.RED, gl.UNSIGNED_BYTE, null);
    for (const side of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, side, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.uniform1i(uniforms.uSpec, 0);
  }

  let center = [0, 0];
  let radius = 100;
  function layout() {
    // 1.25x is enough for glow work and keeps small GPUs at 60 fps.
    const scale = Math.min(devicePixelRatio || 1, 1.25);
    canvas.width = Math.round(innerWidth * scale);
    canvas.height = Math.round(innerHeight * scale);
    const box = anchor.getBoundingClientRect();
    center = [(box.left + box.width / 2) * scale, canvas.height - (box.top + box.height / 2) * scale];
    radius = Math.max(40, (box.width / 2) * 0.94 * scale);
    gl.viewport(0, 0, canvas.width, canvas.height);
  }

  const mode = [1, 0, 0, 0];
  const smooth = new Float32Array(64);
  const bytes = new Uint8Array(64);
  let amp = 0;
  let alert = 0;
  let power = 0.4;
  let time = 0;
  let spin = 0;
  let last = performance.now();
  let frame = 0;

  function draw(now) {
    frame = requestAnimationFrame(draw);
    const dt = Math.max(0, Math.min(0.05, (now - last) / 1000));
    last = now;
    const ease = (rate) => 1 - Math.exp(-dt * rate);
    const target = MODES[state.mode] ?? 0;
    for (let i = 0; i < 4; i++) mode[i] += ((i === target ? 1 : 0) - mode[i]) * ease(7);

    const levels = readLevels(now);
    const quiet = state.mode === 'idle' ? 0.35 : 1;
    const wanted = levels.amp * quiet;
    amp += (wanted - amp) * ease(wanted > amp ? 28 : 8);
    for (let i = 0; i < 64; i++) {
      const v = (levels.spectrum[i] / 255) * quiet;
      smooth[i] += (v - smooth[i]) * ease(v > smooth[i] ? 30 : 9);
      bytes[i] = smooth[i] * 255;
    }
    alert += ((state.alert ? 1 : 0) - alert) * ease(6);
    power += ((state.online ? 1 : 0.38) - power) * ease(3);

    const slow = reduced.matches ? 0.12 : 1;
    time += dt * slow;
    spin += dt * slow * SPIN_SPEED.reduce((sum, v, i) => sum + v * mode[i], 0);

    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, 64, 1, gl.RED, gl.UNSIGNED_BYTE, bytes);
    gl.uniform2f(uniforms.uCenter, center[0], center[1]);
    gl.uniform1f(uniforms.uRadius, radius);
    gl.uniform1f(uniforms.uTime, time % 3600);
    gl.uniform1f(uniforms.uSpin, spin % (Math.PI * 2000));
    gl.uniform1f(uniforms.uAmp, amp);
    gl.uniform1f(uniforms.uAlert, alert);
    gl.uniform1f(uniforms.uPower, power);
    gl.uniform4f(uniforms.uMode, mode[0], mode[1], mode[2], mode[3]);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  function run() {
    cancelAnimationFrame(frame);
    if (state.paused || gl.isContextLost()) return;
    last = performance.now();
    frame = requestAnimationFrame(draw);
  }

  try {
    init();
  } catch (error) {
    console.error('Reactor shader failed:', error);
    return fallback();
  }
  canvas.addEventListener('webglcontextlost', (event) => { event.preventDefault(); cancelAnimationFrame(frame); });
  canvas.addEventListener('webglcontextrestored', () => { init(); layout(); run(); });
  new ResizeObserver(layout).observe(anchor);
  addEventListener('resize', layout);
  layout();
  run();

  return {
    set(next) {
      const wasPaused = state.paused;
      Object.assign(state, next);
      if (state.paused !== wasPaused) run();
    },
  };
}
