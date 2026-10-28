/**
 * The landing page's background: a darkroom. Soft light-blue light leaks drift slowly across the black, faint
 * horizontal streaks pass like film through a projector gate, and a fine grain sits over everything.
 * Raw WebGL (one full-screen triangle), drawn at reduced resolution and scaled up; it's soft, so nobody can tell.
 * Returns a stop function. Reduced motion draws one still frame.
 */
const VERT = `attribute vec2 p; void main() { gl_Position = vec4(p, 0.0, 1.0); }`;

const FRAG = `
precision mediump float;
uniform vec2 uRes;
uniform float uTime, uScroll;
float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), u.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), u.x), u.y);
}
float leak(vec2 uv, vec2 c, float r) { vec2 d = uv - c; return exp(-dot(d, d) / (r * r)); }
void main() {
  vec2 uv = gl_FragCoord.xy / uRes;
  float asp = uRes.x / uRes.y;
  vec2 q = vec2(uv.x * asp, uv.y + uScroll * 0.35); // the leaks drift up slower than the page: depth
  float t = uTime * 0.035;
  vec3 ink = vec3(0.043, 0.043, 0.047);            // #0b0b0c
  vec3 blue = vec3(0.533, 0.773, 0.925);           // #88c5ec
  float l = 0.0;
  l += leak(q, vec2(asp * (0.12 + 0.14 * sin(t * 1.3)), 0.25 + 0.5 * fract(t * 0.11)), 0.5) * 0.6;
  l += leak(q, vec2(asp * (0.86 + 0.1 * cos(t * 0.9)), 0.9 + 0.35 * sin(t * 0.7 + 1.0)), 0.58) * 0.55;
  l += leak(q, vec2(asp * (0.55 + 0.25 * sin(t * 0.6 + 2.0)), -0.1 + 0.6 * fract(t * 0.07 + 0.5)), 0.36) * 0.35;
  l *= 0.6 + 0.4 * noise(q * 2.2 + t);             // break the blobs up so they read as light, not shapes
  // projector streaks: thin horizontal bands that slide sideways
  float band = smoothstep(0.82, 1.0, noise(vec2(uv.y * 34.0, 3.0))) * noise(vec2(uv.x * 2.0 - uTime * 0.08, uv.y * 34.0));
  vec3 col = ink + blue * (l * 0.21 + band * 0.06);
  col += (hash(gl_FragCoord.xy + fract(uTime) * 91.0) - 0.5) * 0.010; // grain
  gl_FragColor = vec4(col, 1.0);
}`;

export function startBackdrop(canvas: HTMLCanvasElement, reducedMotion: boolean): () => void {
  const gl = canvas.getContext("webgl", { antialias: false, alpha: false, powerPreference: "low-power" });
  if (!gl) return () => {};
  const sh = (type: number, src: string) => {
    const s = gl.createShader(type)!;
    gl.shaderSource(s, src);
    gl.compileShader(s);
    return s;
  };
  const prog = gl.createProgram()!;
  gl.attachShader(prog, sh(gl.VERTEX_SHADER, VERT));
  gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, FRAG));
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return () => {};
  gl.useProgram(prog);
  const buf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const loc = gl.getAttribLocation(prog, "p");
  gl.enableVertexAttribArray(loc);
  gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
  const uRes = gl.getUniformLocation(prog, "uRes"), uTime = gl.getUniformLocation(prog, "uTime"), uScroll = gl.getUniformLocation(prog, "uScroll");

  const SCALE = 0.5; // soft light needs few pixels
  const size = () => {
    canvas.width = Math.max(1, Math.round(innerWidth * SCALE));
    canvas.height = Math.max(1, Math.round(innerHeight * SCALE));
    gl.viewport(0, 0, canvas.width, canvas.height);
  };
  size();
  const t0 = performance.now();
  let raf = 0, last = 0;
  const draw = (now: number) => {
    gl.uniform2f(uRes, canvas.width, canvas.height);
    gl.uniform1f(uTime, reducedMotion ? 12 : (now - t0) / 1000);
    gl.uniform1f(uScroll, scrollY / Math.max(1, innerHeight));
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  };
  const loop = (now: number) => {
    raf = requestAnimationFrame(loop);
    if (document.hidden || now - last < 33) return; // ~30 fps is plenty for drifting light
    last = now;
    draw(now);
  };
  const onResize = () => { size(); if (reducedMotion) draw(performance.now()); };
  const onScroll = () => { if (reducedMotion) draw(performance.now()); };
  addEventListener("resize", onResize);
  addEventListener("scroll", onScroll, { passive: true });
  if (reducedMotion) draw(performance.now());
  else raf = requestAnimationFrame(loop);
  return () => {
    cancelAnimationFrame(raf);
    removeEventListener("resize", onResize);
    removeEventListener("scroll", onScroll);
    gl.getExtension("WEBGL_lose_context")?.loseContext();
  };
}
