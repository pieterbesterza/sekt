/**
 * The landing hero's "cutting room floor": raw clips float in depth around a phone. Every few seconds SEKT
 * "decides": the strong clips light up and streak into the phone (which then plays the finished edit), the weak
 * ones go grey and fall away, and fresh footage drifts in from the dark.
 *
 * Plain three.js (no React) so the page can lazy-load it as its own chunk. `start` returns a stop function.
 */
import * as THREE from "three";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/examples/jsm/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";

export type Tag = { el: HTMLElement; text: (s: string) => void };
export type Options = {
  canvas: HTMLCanvasElement;
  host: HTMLElement; // sized box the canvas fills
  clips: string[]; // still images of raw footage (portrait if the name contains "-p")
  portrait: Set<string>;
  edits: { video: HTMLVideoElement; poster: string }[]; // finished SEKT edits that play in the phone
  tags: [HTMLElement, HTMLElement]; // "kept" / "dropped" labels positioned over cards
  reducedMotion: boolean;
};

const BG = 0x0b0b0c;
const ACCENT = new THREE.Color(0x88c5ec);
const CYCLE = 5.6; // seconds per decision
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
  renderer.toneMapping = THREE.NoToneMapping; // so the background is exactly the page's #0b0b0c (no seam under the hero)

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(BG);
  scene.fog = new THREE.Fog(BG, 10, 24);
  const pmrem = new THREE.PMREMGenerator(renderer);
  scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;

  const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 60);
  camera.position.set(0, 0, 14);

  const world = new THREE.Group(); // mouse/scroll tilt the whole floor
  scene.add(world);

  // ---- the phone: a glossy body with the finished edit on its screen
  const PW = 2.3, PH = 4.7;
  const phone = new THREE.Group();
  const body = new THREE.Mesh(
    new THREE.ExtrudeGeometry(roundedRect(PW, PH, 0.34), { depth: 0.16, bevelEnabled: true, bevelThickness: 0.05, bevelSize: 0.05, bevelSegments: 4, curveSegments: 10 }),
    new THREE.MeshStandardMaterial({ color: 0x141416, metalness: 0.75, roughness: 0.28 }),
  );
  body.position.z = -0.21;
  phone.add(body);
  const screens = o.edits.map((e, i) => {
    // reduced motion: the edit's still (a paused <video> never hands WebGL a frame)
    const tex = o.reducedMotion ? new THREE.TextureLoader().load(e.poster, () => loop()) : new THREE.VideoTexture(e.video);
    tex.colorSpace = THREE.SRGBColorSpace;
    const m = new THREE.Mesh(roundedPlane(PW - 0.16, PH - 0.16, 0.27),
      new THREE.MeshBasicMaterial({ map: tex, toneMapped: false, transparent: true, opacity: i === 0 ? 1 : 0 }));
    m.position.z = 0.012 + i * 0.001;
    phone.add(m);
    return m;
  });
  const flash = new THREE.Mesh(roundedPlane(PW - 0.16, PH - 0.16, 0.27),
    new THREE.MeshBasicMaterial({ color: ACCENT.clone().multiplyScalar(2.2), transparent: true, opacity: 0, toneMapped: false, blending: THREE.AdditiveBlending, depthWrite: false }));
  flash.position.z = 0.02;
  phone.add(flash);
  const halo = new THREE.Mesh(roundedPlane(PW + 0.14, PH + 0.14, 0.4),
    new THREE.MeshBasicMaterial({ color: ACCENT.clone().multiplyScalar(1.6), transparent: true, opacity: 0.22, toneMapped: false, depthWrite: false }));
  halo.position.z = -0.3;
  phone.add(halo);
  world.add(phone);
  const key = new THREE.DirectionalLight(0xffffff, 1.1); key.position.set(-4, 5, 8); scene.add(key);
  const rim = new THREE.PointLight(0x88c5ec, 40, 14, 2); rim.position.set(2.5, 1, -2.5); world.add(rim);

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
  const COUNT = small ? 15 : 24;
  const cards: Card[] = [];
  let texCursor = 0;

  function slot(i: number): THREE.Vector3 {
    // a loose shell around the phone, kept clear of its face and thinner towards the camera
    const a = (i / COUNT) * Math.PI * 2 * 1.618 + Math.random() * 0.5;
    const ring = 3.1 + Math.random() * (small ? 2.2 : 3.4);
    const cx = Math.cos(a) * ring;
    // on wide screens the copy owns the left: clips on that side stay close to the phone
    const x = small ? cx * 0.85 : cx < 0 ? -(1.5 + Math.random() * 1.3) : cx * 1.15;
    return new THREE.Vector3(x, Math.sin(a) * ring * 0.62, -4.5 + Math.random() * 6.2);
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
    const card: Card = { group, face, rim: rimM, home, seed: Math.random() * 100, scale: 0.75 + Math.random() * 0.5,
      spin: new THREE.Euler((Math.random() - 0.5) * 0.5, (Math.random() - 0.5) * 0.9, (Math.random() - 0.5) * 0.35),
      state: "float", t0: 0, from: new THREE.Vector3(), fall: new THREE.Vector3() };
    dress(card);
    group.position.copy(home);
    group.rotation.copy(card.spin);
    group.scale.setScalar(card.scale);
    world.add(group);
    cards.push(card);
  }

  // ---- particles: trails behind kept clips, plus faint dust for depth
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
  const DUST = small ? 120 : 220;
  const dGeo = new THREE.BufferGeometry();
  const dPos = new Float32Array(DUST * 3);
  for (let i = 0; i < DUST; i++) dPos.set([(Math.random() - 0.5) * 26, (Math.random() - 0.5) * 14, -10 + Math.random() * 14], i * 3);
  dGeo.setAttribute("position", new THREE.BufferAttribute(dPos, 3));
  const dust = new THREE.Points(dGeo, new THREE.PointsMaterial({ size: 0.05, map: dot, color: 0x9fb3c2, transparent: true, opacity: 0.45, depthWrite: false }));
  scene.add(dust);

  // ---- post: bloom on the accent light only (threshold keeps footage untouched)
  const composer = new EffectComposer(renderer);
  composer.addPass(new RenderPass(scene, camera));
  // threshold 1: only the deliberately over-bright accent (rims, trails, flash) blooms; footage tops out at 1
  const bloom = new UnrealBloomPass(new THREE.Vector2(256, 256), small ? 0.8 : 1.05, 0.55, 1.0);
  composer.addPass(bloom);
  composer.addPass(new OutputPass());

  // ---- layout
  let phoneHome = new THREE.Vector3();
  function resize() {
    const w = o.host.clientWidth, h = o.host.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    composer.setSize(w, h);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    const visW = 2 * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) * camera.position.z * camera.aspect;
    // desktop: the floor sits in the right ~60% (copy owns the left); phones: centred
    const x = camera.aspect > 1.15 ? visW * 0.2 : 0;
    phoneHome = new THREE.Vector3(x, camera.aspect > 1.15 ? -0.1 : 0.15, 0);
    world.position.x = x;
    phone.position.set(0, phoneHome.y, 0);
    const fit = camera.aspect > 1.15 ? 1 : Math.min(1, camera.aspect / 0.78); // portrait stages: shrink the floor to fit
    world.scale.setScalar(fit);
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
    // kept: nearer the camera and sharp-looking; dropped: anything else
    pool.sort((a, b) => b.home.z - a.home.z + (Math.random() - 0.5) * 2.5);
    kept = pool.slice(0, 3);
    dropped = pool.slice(-6).sort(() => Math.random() - 0.5).slice(0, 2);
    for (const c of kept) { c.state = "kept"; c.t0 = now; c.from.copy(c.group.position); }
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

    mouse.x += (mouse.tx - mouse.x) * 0.045;
    mouse.y += (mouse.ty - mouse.y) * 0.045;
    world.rotation.y = mouse.x * 0.22 + (still ? 0 : Math.sin(now * 0.12) * 0.06);
    world.rotation.x = mouse.y * 0.1 - scrollP * 0.18;
    world.position.y = scrollP * 2.4;
    camera.position.z = 14 + scrollP * 3;

    phone.position.y = phoneHome.y + (still ? 0 : Math.sin(now * 0.8) * 0.08);
    phone.rotation.set(0.06 + (still ? 0 : Math.sin(now * 0.5) * 0.02), -0.32 + mouse.x * 0.08, 0.02);
    phone.updateMatrixWorld();
    flash.material.opacity = 0.55 * Math.max(0, 1 - (now - flashAt) / 0.35); // real time: slow GPUs fade it just as fast

    if (!still && now > cycleStart) {
      if (!kept.length && !dropped.length) decide(now);
      const t = now - cycleStart;
      screenTarget.set(0, 0, 0.3);
      phone.localToWorld(screenTarget);
      world.worldToLocal(screenTarget);
      kept.forEach((c, k) => {
        const u = t - 1.1 - k * 0.18; // light up (long enough to read the tag), then fly one after another
        c.rim.material.opacity = Math.min(1, t * 3) * (u < 1 ? 1 : 0); // the choice stays lit until it lands
        if (u > 0) {
          const f = easeIn(u / 1.15);
          // a bezier arc that lifts towards the camera before diving into the screen
          const ctrl = tmp.copy(c.from).lerp(screenTarget, 0.5).add(new THREE.Vector3(0, 1.4, 2.4));
          const p = c.from.clone().multiplyScalar((1 - f) ** 2).add(ctrl.multiplyScalar(2 * (1 - f) * f)).add(screenTarget.clone().multiplyScalar(f * f));
          c.group.position.copy(p);
          c.group.scale.setScalar(c.scale * (1 - f * 0.85));
          c.group.rotation.set(c.spin.x * (1 - f), c.spin.y * (1 - f) + phone.rotation.y * f, c.spin.z * (1 - f));
          if (f < 1) emit(p, small ? 3 : 6);
          if (f >= 1 && c.group.visible) {
            c.group.visible = false;
            flashAt = now;
            if (k === kept.length - 1) { // the last clip lands: switch the phone to the other finished edit
              activeEdit = (activeEdit + 1) % screens.length;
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
      project(kept[0]?.group ?? phone, tagKept, t < 1.7 && kept.length > 0);
      project(dropped[0]?.group ?? phone, tagDropped, t < 1.6 && dropped.length > 0);
      // crossfade the phone to the new edit once the last kept clip has landed
      screens.forEach((s, i) => { s.material.opacity += ((i === activeEdit ? 1 : 0) - s.material.opacity) * 0.12; });

      if (t > 3.0) { // refill: the used clips come back as new footage drifting in from the dark
        for (const c of [...kept, ...dropped]) {
          dress(c);
          c.state = "enter"; c.t0 = now; c.home = slot(Math.floor(Math.random() * COUNT));
          c.group.position.set(c.home.x * 1.3, c.home.y * 1.3, -14);
          c.group.scale.setScalar(c.scale); c.group.visible = true;
          c.rim.material.opacity = 0; c.face.material.opacity = 0; c.face.material.color.setRGB(1, 1, 1);
        }
        kept = []; dropped = [];
        cycleStart = now + CYCLE - 3.0;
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
    if (!still) dust.rotation.y = now * 0.01;

    composer.render();
  }

  function loop() {
    cancelAnimationFrame(raf);
    if (!visible || document.hidden) return;
    frame();
    if (o.reducedMotion) return; // one still frame, re-drawn on resize/visibility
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
    dot.dispose();
    pmrem.dispose();
    composer.dispose();
    renderer.dispose();
  };
}
