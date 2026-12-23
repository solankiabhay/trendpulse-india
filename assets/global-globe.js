import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

(() => {
  "use strict";
  const host = document.querySelector(".gi-three-globe-stage");
  const globeShell = host?.closest(".gi-three-globe");
  if (!host || !globeShell) return;

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 100);
  camera.position.set(0, 0, 5.25);

  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "high-performance" });
  } catch (error) {
    globeShell.classList.add("gi-three-fallback-active");
    console.warn("3D globe unavailable; showing visual fallback.", error);
    return;
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.6));
  renderer.setSize(Math.max(host.clientWidth, 260), Math.max(host.clientHeight, 260), false);
  renderer.outputEncoding = THREE.sRGBEncoding;
  renderer.domElement.setAttribute("aria-hidden", "true");
  host.appendChild(renderer.domElement);

  scene.add(new THREE.AmbientLight(0x91bce8, 0.72));
  const key = new THREE.DirectionalLight(0xe2f3ff, 2.05);
  key.position.set(-3, 2.5, 4);
  scene.add(key);
  const fill = new THREE.DirectionalLight(0x168cff, 1.15);
  fill.position.set(3, -1, -2);
  scene.add(fill);
  const rim = new THREE.PointLight(0x36aaff, 1.7, 12);
  rim.position.set(0, 1.8, -2.5);
  scene.add(rim);

  const earthGroup = new THREE.Group();
  scene.add(earthGroup);
  const loader = new THREE.TextureLoader();
  const loadTexture = (url, onLoad, onError) => loader.load(url, onLoad, undefined, onError);
  const earthMaterial = new THREE.MeshPhongMaterial({
    color: 0xffffff,
    shininess: 22,
    specular: new THREE.Color(0x426b91)
  });
  const earth = new THREE.Mesh(new THREE.SphereGeometry(1.34, 96, 96), earthMaterial);
  earthGroup.add(earth);

  const makeFallbackTexture = () => {
    const canvas = document.createElement("canvas");
    canvas.width = 1024; canvas.height = 512;
    const ctx = canvas.getContext("2d");
    const gradient = ctx.createLinearGradient(0, 0, 0, 512);
    gradient.addColorStop(0, "#145080"); gradient.addColorStop(.5, "#0b3762"); gradient.addColorStop(1, "#061b36");
    ctx.fillStyle = gradient; ctx.fillRect(0, 0, 1024, 512);
    ctx.fillStyle = "#3e9a91";
    const continents = [
      [[120,80],[190,50],[245,85],[230,145],[190,180],[175,250],[130,210],[105,140]],
      [[255,250],[300,270],[320,350],[290,440],[255,390],[240,310]],
      [[460,85],[550,65],[640,90],[720,70],[820,120],[800,190],[730,205],[680,180],[620,230],[550,200],[500,150]],
      [[520,210],[585,220],[610,300],[570,390],[530,340],[500,270]],
      [[770,330],[850,320],[890,365],[850,405],[790,390]]
    ];
    continents.forEach(poly => { ctx.beginPath(); poly.forEach(([x,y],i)=>i?ctx.lineTo(x,y):ctx.moveTo(x,y)); ctx.closePath(); ctx.fill(); });
    const texture = new THREE.CanvasTexture(canvas); texture.encoding = THREE.sRGBEncoding; return texture;
  };
  loadTexture("https://threejs.org/examples/textures/planets/earth_atmos_2048.jpg",
    texture => { texture.encoding = THREE.sRGBEncoding; earthMaterial.map = texture; earthMaterial.needsUpdate = true; },
    () => { earthMaterial.map = makeFallbackTexture(); earthMaterial.needsUpdate = true; });
  loadTexture("https://threejs.org/examples/textures/planets/earth_normal_2048.jpg",
    texture => { earthMaterial.normalMap = texture; earthMaterial.normalScale.set(.42,.42); earthMaterial.needsUpdate = true; });
  loadTexture("https://threejs.org/examples/textures/planets/earth_specular_2048.jpg",
    texture => { earthMaterial.specularMap = texture; earthMaterial.needsUpdate = true; });

  const cloudMaterial = new THREE.MeshPhongMaterial({ color: 0xffffff, transparent: true, opacity: .23, depthWrite: false });
  const clouds = new THREE.Mesh(new THREE.SphereGeometry(1.365, 72, 72), cloudMaterial);
  earthGroup.add(clouds);
  loadTexture("https://threejs.org/examples/textures/planets/earth_clouds_1024.png",
    texture => { cloudMaterial.map = texture; cloudMaterial.alphaMap = texture; cloudMaterial.needsUpdate = true; },
    () => { cloudMaterial.opacity = .055; });

  const atmosphere = new THREE.Mesh(
    new THREE.SphereGeometry(1.43, 64, 64),
    new THREE.MeshBasicMaterial({ color: 0x258ee8, transparent: true, opacity: .10, side: THREE.BackSide, blending: THREE.AdditiveBlending })
  );
  earthGroup.add(atmosphere);

  const starGeometry = new THREE.BufferGeometry();
  const starPositions = [];
  for (let i=0;i<1800;i++) {
    const radius = 5 + Math.random()*15;
    const theta = Math.random()*Math.PI*2;
    const phi = Math.acos(2*Math.random()-1);
    starPositions.push(radius*Math.sin(phi)*Math.cos(theta), radius*Math.sin(phi)*Math.sin(theta), radius*Math.cos(phi));
  }
  starGeometry.setAttribute("position", new THREE.Float32BufferAttribute(starPositions,3));
  const stars = new THREE.Points(starGeometry, new THREE.PointsMaterial({ color: 0x9bcfff, size: .018, transparent: true, opacity: .7, sizeAttenuation: true }));
  scene.add(stars);

  const addMarker = (lat, lon, color) => {
    const phi = (90-lat)*Math.PI/180, theta = (lon+180)*Math.PI/180, r = 1.355;
    const marker = new THREE.Mesh(new THREE.SphereGeometry(.027, 12, 12), new THREE.MeshBasicMaterial({ color }));
    marker.position.set(-r*Math.sin(phi)*Math.cos(theta), r*Math.cos(phi), r*Math.sin(phi)*Math.sin(theta));
    earthGroup.add(marker);
    const halo = new THREE.Mesh(new THREE.SphereGeometry(.052, 12, 12), new THREE.MeshBasicMaterial({ color, transparent:true, opacity:.17 }));
    halo.position.copy(marker.position); earthGroup.add(halo);
  };
  addMarker(28.6,77.2,0xffd27c);
  addMarker(25.2,55.3,0x62d4ff);
  addMarker(40.7,-74,0x82baff);

  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = .055;
  controls.enablePan = false;
  controls.enableZoom = false;
  controls.autoRotate = false;
  controls.minPolarAngle = Math.PI*.28;
  controls.maxPolarAngle = Math.PI*.72;

  let frame = 0, last = 0, visible = true;
  const clock = new THREE.Clock();
  const resize = () => {
    const width = Math.max(host.clientWidth, 260);
    const height = Math.max(host.clientHeight, 260);
    camera.aspect = width/height;
    camera.updateProjectionMatrix();
    renderer.setSize(width,height,false);
  };
  const animate = (now) => {
    if (!visible || document.hidden) { frame = 0; return; }
    const delta = Math.min(clock.getDelta(), .05);
    earth.rotation.y += delta * .16;
    clouds.rotation.y += delta * .205;
    stars.rotation.y -= delta * .003;
    controls.update();
    renderer.render(scene,camera);
    frame = requestAnimationFrame(animate);
    last = now;
  };
  const start = () => { if (!frame && visible && !document.hidden) { clock.start(); frame=requestAnimationFrame(animate); } };
  const stop = () => { if (frame) { cancelAnimationFrame(frame); frame=0; } };
  if ("IntersectionObserver" in window) {
    const observer = new IntersectionObserver(entries => { visible=entries[0].isIntersecting; visible?start():stop(); }, { threshold:.04 });
    observer.observe(globeShell);
  }
  if ("ResizeObserver" in window) new ResizeObserver(resize).observe(host);
  else window.addEventListener("resize",resize,{passive:true});
  document.addEventListener("visibilitychange",()=>document.hidden?stop():start());
  resize();
  start();
})();
