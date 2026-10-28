/**
 * The landing hero's "cutting room floor". A generated photograph (a hand holding a phone in a dark room, its screen
 * chroma-key green) is the backdrop; a shader keys the green out and plays the real SEKT edits on the screen,
 * perspective-correct. Raw clips float in 3D in front of it. Every few seconds SEKT "decides": the strong clips
 * light up and fly into the phone's screen, the weak ones go grey and fall away, and fresh footage drifts in.
 *
 * Plain three.js (no React) so the page can lazy-load it as its own chunk. `start` returns a stop function.
 */
import * as THREE from "three";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/examples/jsm/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";

export type Options = {
  canvas: HTMLCanvasElement;
  host: HTMLElement; // sized box the canvas fills
  clips: string[]; // still images of raw footage
  portrait: Set<string>;
  // the photograph: its pixel size, the green screen's corners (tl, tr, br, bl as 0..1 of width/height from the
  // top-left) and the horizontal point to keep in view when a narrow screen crops it
  backdrop: { src: string; width: number; height: number; screen: [number, number][]; focusX: number };
  edits: { video: HTMLVideoElement; poster: string }[]; // finished SEKT edits that play on the phone
  tags: [HTMLElement, HTMLElement]; // "kept" / "dropped" labels positioned over cards
  reducedMotion: boolean;
};

const BG = 0x0b0b0c;
const ACCENT = new THREE.Color(0x88c5ec);
const CYCLE = 5.6; // seconds per decision
const BD = 30; // the backdrop's distance from the camera
const ease = (t: number) => 1 - Math.pow(1 - Math.min(1, Math.max(0, t)), 3);
const easeIn = (t: number) => Math.pow(Math.min(1, Math.max(0, t)), 2.2);

function roundedRect(w: number, h: number, r: number): THREE.Shape {
  const s = new THREE.Shape();
  const x = -w / 2, y = -h / 2;
  s.moveTo(x + r, y);
  s.lineTo(x + w - r, y); s.quadraticCurveTo(x + w, y, x + w, y + r);
  s.lineTo(x + w, y + h - r); s.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  s.lineTo(x + r, y + h); s.quadraticCurveTo(x, y + h, x, y + h - r);
  s.lineTo(x, y + r); s.quadraticCurveTo(x, y, x + r, y);
  return s;
}

/** A flat rounded rectangle whose UVs span 0..1 (ShapeGeometry's UVs are raw coordinates). */
function roundedPlane(w: number, h: number, r: number): THREE.ShapeGeometry {
  const g = new THREE.ShapeGeometry(roundedRect(w, h, r), 6);
  const pos = g.attributes.position, uv = g.attributes.uv;
  for (let i = 0; i < pos.count; i++) uv.setXY(i, pos.getX(i) / w + 0.5, pos.getY(i) / h + 0.5);
  return g;
}

/** Homography from the screen quad (texture uv; corners tl, tr, br, bl) to the unit square, (0,0) bottom-left. */
function quadToSquare(q: [number, number][]): THREE.Matrix3 {
  // square -> quad (Heckbert's projective mapping), then inverted
  const [x0, y0] = q[3], [x1, y1] = q[2], [x2, y2] = q[1], [x3, y3] = q[0]; // (0,0) bl, (1,0) br, (1,1) tr, (0,1) tl
  const dx1 = x1 - x2, dx2 = x3 - x2, dx3 = x0 - x1 + x2 - x3;
  const dy1 = y1 - y2, dy2 = y3 - y2, dy3 = y0 - y1 + y2 - y3;
  const den = dx1 * dy2 - dx2 * dy1;
  const g = (dx3 * dy2 - dx2 * dy3) / den, h = (dx1 * dy3 - dx3 * dy1) / den;
  return new THREE.Matrix3().set(
    x1 - x0 + g * x1, x3 - x0 + h * x3, x0,
    y1 - y0 + g * y1, y3 - y0 + h * y3, y0,
    g, h, 1,
  ).invert();
}

function dotTexture(): THREE.Texture {
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const g = c.getContext("2d")!;
  const grd = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  grd.addColorStop(0, "rgba(255,255,255,1)");
  grd.addColorStop(0.35, "rgba(255,255,255,0.55)");
  grd.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = grd;
  g.fillRect(0, 0, 64, 64);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

const BACKDROP_VERT = /* glsl */ `
varying vec2 vUv;
void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`;

const BACKDROP_FRAG = /* glsl */ `
uniform sampler2D uImage, uVideoA, uVideoB;
uniform float uMix, uFlash, uScrim, uVidScale, uTime;
uniform vec4 uCrop;      // image uv = crop.xy + vUv * crop.zw (cover fit)
uniform mat3 uH;         // image uv -> the screen's unit square
uniform vec3 uAccent;
varying vec2 vUv;
float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
void main() {
  vec2 iuv = uCrop.xy + vUv * uCrop.zw;
  vec3 c = texture2D(uImage, iuv).rgb;
  // chroma key: the generated screen is pure green; soft edges keep the rounded corners and camera cut-out
  float spill = c.g - max(c.r, c.b);
  float key = smoothstep(0.07, 0.24, spill);
  vec3 p = uH * vec3(iuv, 1.0);
  vec2 s = p.xy / p.z;
  vec2 vuv = vec2(0.5 + (s.x - 0.5) * uVidScale, s.y);
  vec3 v = mix(texture2D(uVideoA, vuv).rgb, texture2D(uVideoB, vuv).rgb, uMix);
  vec3 lit = c;
  lit.g = mix(c.g, max(c.r, c.b), clamp(spill * 10.0, 0.0, 1.0)); // no green fringe on the bezel
  vec3 col = mix(lit, v * 0.94, key) + uAccent * uFlash * key * 2.2;
  // the headline side: the glowing footage behind it sinks into the dark
  col *= mix(1.0, mix(0.07, 1.0, smoothstep(0.3, 0.72, vUv.x)), uScrim);
  // settle into the page at the bottom edge
  col *= mix(0.5, 1.0, smoothstep(0.0, 0.16, vUv.y));
  col += (hash(vUv * 900.0 + fract(uTime)) - 0.5) * 0.008; // a little film grain
  gl_FragColor = vec4(col, 1.0);
}`;

type Card = {
  group: THREE.Group;
  face: THREE.Mesh<THREE.ShapeGeometry, THREE.MeshBasicMaterial>;
  rim: THREE.Mesh<THREE.ShapeGeometry, THREE.MeshBasicMaterial>;
  home: THREE.Vector3; // resting slot
  spin: THREE.Euler;
  seed: number;
  scale: number;
  state: "float" | "kept" | "dropped" | "enter";
  t0: number; // when the current state began
  from: THREE.Vector3;
  fall: THREE.Vector3;
};

export function start(o: Options): () => void {
  const small = matchMedia("(max-width: 899px)").matches;
  const renderer = new THREE.WebGLRenderer({ canvas: o.canvas, antialias: true, powerPreference: "high-performance" });
  renderer.setPixelRatio(Math.min(devicePixelRatio, small ? 1.5 : 1.75));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.NoToneMapping;

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(BG);
  scene.fog = new THREE.Fog(BG, 12, 30);

  const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 80);
  camera.position.set(0, 0, 14);
  scene.add(camera); // the backdrop rides on the camera

  const world = new THREE.Group(); // the floating clips; mouse and scroll tilt it
  scene.add(world);

  // ---- the backdrop: the photograph, its green screen playing the finished edits
  const imgTex = new THREE.TextureLoader().load(o.backdrop.src, () => { if (o.reducedMotion) loop(); });
  imgTex.colorSpace = THREE.SRGBColorSpace;
  const edits = o.edits.map((e) => {
    // reduced motion: the edit's still (a paused <video> never hands WebGL a frame)
    const t = o.reducedMotion ? new THREE.TextureLoader().load(e.poster, () => loop()) : new THREE.VideoTexture(e.video);
    t.colorSpace = THREE.SRGBColorSpace;
    return t;
  });
  const quad = o.backdrop.screen.map(([x, y]) => [x, 1 - y] as [number, number]); // to texture uv (y up)
  const W = o.backdrop.width, H = o.backdrop.height;
  const screenW = Math.hypot((quad[1][0] - quad[0][0]) * W, (quad[1][1] - quad[0][1]) * H);
  const screenH = Math.hypot((quad[3][0] - quad[0][0]) * W, (quad[3][1] - quad[0][1]) * H);
  const uniforms = {
    uImage: { value: imgTex }, uVideoA: { value: edits[0] }, uVideoB: { value: edits[1] ?? edits[0] },
    uMix: { value: 0 }, uFlash: { value: 0 }, uScrim: { value: small ? 0 : 1 }, uTime: { value: 0 },
    uVidScale: { value: screenW / screenH / (9 / 16) }, // cover the taller screen: crop the edit's sides a little
    uCrop: { value: new THREE.Vector4(0, 0, 1, 1) }, uH: { value: quadToSquare(quad) },
    uAccent: { value: new THREE.Vector3(ACCENT.r, ACCENT.g, ACCENT.b) },
  };
  const backdrop = new THREE.Mesh(new THREE.PlaneGeometry(1, 1),
    new THREE.ShaderMaterial({ uniforms, vertexShader: BACKDROP_VERT, fragmentShader: BACKDROP_FRAG, depthWrite: false, fog: false }));
  backdrop.position.z = -BD;
  backdrop.renderOrder = -1;
  camera.add(backdrop);
  const screenUv = new THREE.Vector2(quad.reduce((a, q) => a + q[0], 0) / 4, quad.reduce((a, q) => a + q[1], 0) / 4);

  // ---- clips
  const loader = new THREE.TextureLoader();
  const textures = o.clips.map((src) => {
    const t = loader.load(src, () => { if (o.reducedMotion) loop(); }); // the still frame redraws as footage arrives
    t.colorSpace = THREE.SRGBColorSpace;
    t.anisotropy = 4;
    return { t, portrait: o.portrait.has(src) };
  });
  const geo = {
    land: { face: roundedPlane(1.78, 1.0, 0.07), rim: roundedPlane(1.9, 1.12, 0.11) },
    port: { face: roundedPlane(1.0, 1.78, 0.07), rim: roundedPlane(1.12, 1.9, 0.11) },
  };
  const COUNT = small ? 12 : 20;
  const cards: Card[] = [];
  let texCursor = 0;

  function slot(i: number): THREE.Vector3 {
    // a loose ring around the phone, clear of its screen; on wide screens the copy owns the left
    const a = (i / COUNT) * Math.PI * 2 * 1.618 + Math.random() * 0.5;
    const ring = (small ? 3.4 : 4.3) + Math.random() * (small ? 1.6 : 2.4); // wide enough to leave the screen clear
    const cx = Math.cos(a) * ring;
    const x = small ? cx * 0.9 : cx < 0 ? -(3.4 + Math.random() * 1.1) : cx * 1.05;
    let y = Math.sin(a) * ring * 0.72;
    if (Math.abs(x) < 2.6 && Math.abs(y) < 4) y = Math.sign(y || 1) * (4 + Math.random()); // never in front of the screen
    return new THREE.Vector3(x, y, -3 + Math.random() * 5);
  }

  function dress(card: Card) {
    const tx = textures[texCursor++ % textures.length];
    const g = tx.portrait ? geo.port : geo.land;
    card.face.geometry = g.face;
    card.rim.geometry = g.rim;
    card.face.material.map = tx.t;
    card.face.material.needsUpdate = true;
  }

  for (let i = 0; i < COUNT; i++) {
    const face = new THREE.Mesh(geo.land.face, new THREE.MeshBasicMaterial({ transparent: true, toneMapped: false, side: THREE.DoubleSide }));
    const rimM = new THREE.Mesh(geo.land.rim, new THREE.MeshBasicMaterial({ color: ACCENT.clone().multiplyScalar(3.2), transparent: true, opacity: 0, toneMapped: false, depthWrite: false }));
    rimM.position.z = -0.01;
    const group = new THREE.Group();
    group.add(rimM, face);
    const home = slot(i);
    const card: Card = { group, face, rim: rimM, home, seed: Math.random() * 100, scale: 0.7 + Math.random() * 0.45,
      spin: new THREE.Euler((Math.random() - 0.5) * 0.5, (Math.random() - 0.5) * 0.9, (Math.random() - 0.5) * 0.35),
      state: "float", t0: 0, from: new THREE.Vector3(), fall: new THREE.Vector3() };
    dress(card);
    group.position.copy(home);
    group.rotation.copy(card.spin);
    group.scale.setScalar(card.scale);
    world.add(group);
    cards.push(card);
  }

  // ---- particles: trails behind kept clips
  const MAXP = 700;
  const pPos = new Float32Array(MAXP * 3), pLife = new Float32Array(MAXP), pVel = new Float32Array(MAXP * 3);
  const pGeo = new THREE.BufferGeometry();
  pGeo.setAttribute("position", new THREE.BufferAttribute(pPos, 3));
  const pCol = new Float32Array(MAXP * 3);
  pGeo.setAttribute("color", new THREE.BufferAttribute(pCol, 3));
  const dot = dotTexture();
  const trails = new THREE.Points(pGeo, new THREE.PointsMaterial({ size: 0.2, map: dot, vertexColors: true, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, toneMapped: false }));
  world.add(trails);
  let pNext = 0;
  function emit(p: THREE.Vector3, n: number) {
    for (let k = 0; k < n; k++) {
      const i = pNext++ % MAXP;
      pPos.set([p.x + (Math.random() - 0.5) * 0.25, p.y + (Math.random() - 0.5) * 0.25, p.z + (Math.random() - 0.5) * 0.25], i * 3);
      pVel.set([(Math.random() - 0.5) * 0.4, (Math.random() - 0.5) * 0.4, (Math.random() - 0.5) * 0.4], i * 3);
      pLife[i] = 1;
    }
  }

  // ---- post: bloom on the over-bright accent only (footage and the photograph top out at 1)
  const composer = new EffectComposer(renderer);
  composer.addPass(new RenderPass(scene, camera));
  composer.addPass(new UnrealBloomPass(new THREE.Vector2(256, 256), small ? 0.8 : 1.05, 0.55, 1.0));
  composer.addPass(new OutputPass());

  // the phone screen's centre on the backdrop, in camera space (updated with the crop)
  const screenCam = new THREE.Vector3();
  function placeScreen() {
    const crop = uniforms.uCrop.value;
    screenCam.set(((screenUv.x - crop.x) / crop.z - 0.5) * backdrop.scale.x, ((screenUv.y - crop.y) / crop.w - 0.5) * backdrop.scale.y, -BD);
  }

  // ---- layout: the backdrop covers the view; the clips gather around the phone in the photo
  function resize() {
    const w = o.host.clientWidth, h = o.host.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    composer.setSize(w, h);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    const visH = 2 * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) * BD;
    backdrop.scale.set(visH * camera.aspect, visH, 1);
    // cover crop, keeping the phone in view on narrow screens
    const A = camera.aspect, I = W / H, crop = uniforms.uCrop.value;
    if (A >= I) crop.set(0, (1 - I / A) * 0.5, 1, I / A);
    else { const sx = A / I; crop.set(Math.min(1 - sx, Math.max(0, o.backdrop.focusX - sx / 2)), 0, sx, 1); }
    placeScreen();
    // the clips orbit the point on the z=0 plane that lines up with the screen
    const k = camera.position.z / BD;
    world.position.set(screenCam.x * k, screenCam.y * k, 0);
    world.scale.setScalar(camera.aspect > 1.15 ? 1 : Math.min(1, camera.aspect / 0.78));
  }
  const ro = new ResizeObserver(() => { resize(); if (o.reducedMotion) loop(); });
  ro.observe(o.host);
  resize();

  // ---- input
  const mouse = { x: 0, y: 0, tx: 0, ty: 0 };
  const onMove = (e: PointerEvent) => {
    mouse.tx = (e.clientX / innerWidth) * 2 - 1;
    mouse.ty = (e.clientY / innerHeight) * 2 - 1;
  };
  addEventListener("pointermove", onMove, { passive: true });
  let scrollP = 0;
  const onScroll = () => { scrollP = Math.min(1, Math.max(0, scrollY / Math.max(1, o.host.clientHeight))); };
  addEventListener("scroll", onScroll, { passive: true });

  // ---- the decision cycle
  let cycleStart = 1.2; // first cut shortly after load
  let flashAt = -10;
  let activeEdit = 0;
  let kept: Card[] = [];
  let dropped: Card[] = [];
  const screenTarget = new THREE.Vector3();
  const tmp = new THREE.Vector3();
  const [tagKept, tagDropped] = o.tags;

  function decide(now: number) {
    const pool = cards.filter((c) => c.state === "float");
    pool.sort((a, b) => b.home.z - a.home.z + (Math.random() - 0.5) * 2.5); // nearer the camera: the "sharp" ones
    kept = pool.slice(0, 3);
    dropped = pool.slice(-6).sort(() => Math.random() - 0.5).slice(0, 2);
    for (const c of kept) {
      c.state = "kept"; c.t0 = now; c.from.copy(c.group.position);
      c.face.material.fog = false; c.face.material.needsUpdate = true; // stays bright all the way into the screen
    }
    for (const c of dropped) {
      c.state = "dropped"; c.t0 = now; c.from.copy(c.group.position);
      c.fall.set((Math.random() - 0.5) * 1.5, -(2.5 + Math.random() * 2), (Math.random() - 0.5) * 1.5);
    }
  }

  function project(obj: THREE.Object3D, el: HTMLElement, show: boolean) {
    if (!show) { el.style.opacity = "0"; return; }
    obj.getWorldPosition(tmp);
    tmp.project(camera);
    const r = o.host.getBoundingClientRect();
    // follow the card, but never closer than 16px to the screen edge (the tag's own margin-left is -10px)
    const x = Math.min(Math.max(((tmp.x + 1) / 2) * r.width, 26), r.width - el.offsetWidth - 6);
    el.style.transform = `translate(${x}px, ${((1 - tmp.y) / 2) * r.height}px)`;
    el.style.opacity = "1";
  }

  const clock = new THREE.Clock();
  let raf = 0;
  let visible = true;
  const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting; if (visible) loop(); }, { threshold: 0 });
  io.observe(o.host);
  const onVis = () => { if (!document.hidden) loop(); };
  document.addEventListener("visibilitychange", onVis);

  function frame() {
    const dt = Math.min(0.05, clock.getDelta());
    const now = clock.elapsedTime;
    const still = o.reducedMotion;
    uniforms.uTime.value = now;

    mouse.x += (mouse.tx - mouse.x) * 0.045;
    mouse.y += (mouse.ty - mouse.y) * 0.045;
    world.rotation.y = mouse.x * 0.16 + (still ? 0 : Math.sin(now * 0.12) * 0.05);
    world.rotation.x = mouse.y * 0.08 - scrollP * 0.15;
    camera.position.y = -scrollP * 1.2; // the clips drift up as the page scrolls; the backdrop rides with the camera
    camera.updateMatrixWorld();
    uniforms.uFlash.value = Math.max(0, 1 - (now - flashAt) / 0.4) * 0.85; // real time: slow GPUs fade it just as fast
    uniforms.uMix.value += ((activeEdit === 1 ? 1 : 0) - uniforms.uMix.value) * Math.min(1, dt * 5);

    if (!still && now > cycleStart) {
      if (!kept.length && !dropped.length) decide(now);
      const t = now - cycleStart;
      screenTarget.copy(screenCam);
      camera.localToWorld(screenTarget);
      world.updateMatrixWorld();
      world.worldToLocal(screenTarget);
      kept.forEach((c, k) => {
        const u = t - 1.1 - k * 0.18; // light up (long enough to read the tag), then fly one after another
        c.rim.material.opacity = Math.min(1, t * 3) * (u < 0.55 ? 1 : Math.max(0, 1 - (u - 0.55) * 3));
        if (u > 0) {
          const f = easeIn(u / 1.25);
          // an arc that lifts towards the camera, then dives back into the phone's screen
          const ctrl = tmp.copy(c.from).lerp(screenTarget, 0.35).add(new THREE.Vector3(0, 1.6, 3.2));
          const p = c.from.clone().multiplyScalar((1 - f) ** 2).add(ctrl.multiplyScalar(2 * (1 - f) * f)).add(screenTarget.clone().multiplyScalar(f * f));
          c.group.position.copy(p);
          c.group.scale.setScalar(c.scale * (1 - f * 0.7));
          c.group.rotation.set(c.spin.x * (1 - f), c.spin.y * (1 - f), c.spin.z * (1 - f));
          c.face.material.opacity = 1 - Math.max(0, (f - 0.82) / 0.18);
          if (f < 0.95) emit(p, small ? 3 : 6);
          if (f >= 1 && c.group.visible) {
            c.group.visible = false;
            flashAt = now;
            if (k === kept.length - 1) { // the last clip lands: the phone switches to the other finished edit
              activeEdit = (activeEdit + 1) % o.edits.length;
              const v = o.edits[activeEdit].video;
              v.currentTime = 0;
              v.play().catch(() => {});
            }
          }
        }
      });
      dropped.forEach((c) => {
        const u = Math.max(0, t - 0.5);
        const grey = 1 - Math.min(1, t * 2) * 0.62;
        c.face.material.color.setRGB(grey, grey, grey);
        const f = easeIn(u / 1.8);
        c.group.position.copy(c.from).addScaledVector(c.fall, f);
        c.group.rotation.x = c.spin.x + f * 1.6;
        c.group.rotation.z = c.spin.z + f * 0.9 * Math.sign(c.fall.x || 1);
        c.face.material.opacity = 1 - ease(u / 1.8);
        if (u > 1.8) c.group.visible = false;
      });
      project(kept[0]?.group ?? world, tagKept, t < 1.7 && kept.length > 0);
      project(dropped[0]?.group ?? world, tagDropped, t < 1.6 && dropped.length > 0);

      if (t > 3.2) { // refill: the used clips come back as new footage drifting in from the dark
        for (const c of [...kept, ...dropped]) {
          dress(c);
          c.state = "enter"; c.t0 = now; c.home = slot(Math.floor(Math.random() * COUNT));
          c.group.position.set(c.home.x * 1.3, c.home.y * 1.3, -12);
          c.group.scale.setScalar(c.scale); c.group.visible = true;
          c.rim.material.opacity = 0; c.face.material.opacity = 0; c.face.material.color.setRGB(1, 1, 1);
          c.face.material.fog = true; c.face.material.needsUpdate = true;
        }
        kept = []; dropped = [];
        cycleStart = now + CYCLE - 3.2;
      }
    }

    for (const c of cards) {
      if (c.state === "float" || c.state === "enter") {
        const s = c.seed;
        const drift = still ? 0 : 1;
        const target = tmp.set(c.home.x + Math.sin(now * 0.35 + s) * 0.18 * drift, c.home.y + Math.cos(now * 0.42 + s * 1.7) * 0.22 * drift, c.home.z);
        c.group.position.lerp(target, c.state === "enter" ? 0.035 : 0.08);
        c.group.rotation.set(c.spin.x + Math.sin(now * 0.3 + s) * 0.08 * drift, c.spin.y + Math.cos(now * 0.25 + s) * 0.1 * drift, c.spin.z);
        if (c.state === "enter") {
          c.face.material.opacity = Math.min(1, (now - c.t0) / 1.4);
          if (now - c.t0 > 2) c.state = "float";
        }
      }
    }

    for (let i = 0; i < MAXP; i++) {
      if (pLife[i] <= 0) { pCol.set([0, 0, 0], i * 3); continue; }
      pLife[i] -= dt * 1.4;
      pPos[i * 3] += pVel[i * 3] * dt; pPos[i * 3 + 1] += pVel[i * 3 + 1] * dt; pPos[i * 3 + 2] += pVel[i * 3 + 2] * dt;
      const l = Math.max(0, pLife[i]) * 1.6;
      pCol.set([ACCENT.r * l, ACCENT.g * l, ACCENT.b * l], i * 3);
    }
    pGeo.attributes.position.needsUpdate = true;
    pGeo.attributes.color.needsUpdate = true;

    composer.render();
  }

  function loop() {
    cancelAnimationFrame(raf);
    if (!visible || document.hidden) return;
    frame();
    if (o.reducedMotion) return; // one still frame, re-drawn on resize, visibility and texture load
    raf = requestAnimationFrame(loop);
  }
  loop();

  return () => {
    cancelAnimationFrame(raf);
    ro.disconnect();
    io.disconnect();
    removeEventListener("pointermove", onMove);
    removeEventListener("scroll", onScroll);
    document.removeEventListener("visibilitychange", onVis);
    scene.traverse((ob) => {
      const m = ob as THREE.Mesh;
      m.geometry?.dispose?.();
      const mat = m.material as THREE.Material | THREE.Material[] | undefined;
      (Array.isArray(mat) ? mat : mat ? [mat] : []).forEach((x) => x.dispose());
    });
    Object.values(geo).forEach((g) => { g.face.dispose(); g.rim.dispose(); });
    textures.forEach((x) => x.t.dispose());
    edits.forEach((t) => t.dispose());
    imgTex.dispose();
    dot.dispose();
    composer.dispose();
    renderer.dispose();
  };
}
