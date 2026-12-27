// The opening: dawn over an original Art Deco exchange, through the brass doors, lights, bell. Five seconds.
import { Canvas, useFrame } from "@react-three/fiber";
import { Bloom, EffectComposer } from "@react-three/postprocessing";
import { gsap } from "gsap";
import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { act } from "../lib/api";
import { play } from "../lib/sound";
import { useStore } from "../lib/store";

interface Timeline {
  camZ: number; camY: number; door: number; dawn: number; lights: number; bell: number;
}

const BRASS = { color: "#e8b455", metalness: 0.55, roughness: 0.3, emissive: "#5a3a0c", emissiveIntensity: 0.45 };
const STONE = { color: "#c2a877", roughness: 0.85 };

function sign(text: string, sub: string) {
  const c = document.createElement("canvas");
  c.width = 1024;
  c.height = 192;
  const g = c.getContext("2d")!;
  g.fillStyle = "#17110d";
  g.fillRect(0, 0, 1024, 192);
  g.strokeStyle = "#c6923b";
  g.lineWidth = 8;
  g.strokeRect(10, 10, 1004, 172);
  g.textAlign = "center";
  g.fillStyle = "#f3d488";
  g.font = "88px Limelight, serif";
  g.fillText(text, 512, 108);
  g.font = "44px 'Rozha One', serif";
  g.fillText(sub, 512, 164);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

/** A chalk board. The rows are chalk strokes, not figures: there are no prices before the market data loads. */
function chalkboard(title: string, seed: number) {
  const c = document.createElement("canvas");
  c.width = 640;
  c.height = 384;
  const g = c.getContext("2d")!;
  g.fillStyle = "#101c18";
  g.fillRect(0, 0, 640, 384);
  g.strokeStyle = "rgba(241,228,198,0.35)";
  g.lineWidth = 2;
  for (const x of [300, 420, 530]) {
    g.beginPath();
    g.moveTo(x, 84);
    g.lineTo(x, 368);
    g.stroke();
  }
  g.textAlign = "center";
  g.fillStyle = "#f1e4c6";
  g.font = "44px 'Rozha One', serif";
  g.fillText(title, 320, 56);
  let r = seed;
  const rnd = () => (r = (r * 16807) % 2147483647) / 2147483647;
  g.lineCap = "round";
  for (let y = 108; y < 372; y += 33) {
    for (const [x, w] of [[28, 235], [318, 82], [438, 74], [548, 66]]) {
      g.strokeStyle = `rgba(241,228,198,${0.45 + rnd() * 0.45})`;
      g.lineWidth = 5;
      g.beginPath();
      g.moveTo(x, y);
      const end = x + w * (0.55 + rnd() * 0.45);
      for (let k = x; k < end; k += 7) g.lineTo(k, y + (rnd() - 0.5) * 11);
      g.stroke();
    }
  }
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

const WOOD = { color: "#5a3420", roughness: 0.55, metalness: 0.05 };
// torn slips left on the floor: x, z, turn
const SLIPS = Array.from({ length: 46 }, (_, i) => {
  const a = i * 2.39996;
  const d = 0.6 + ((i * 37) % 46) / 46 * 4.6;
  return [Math.cos(a) * d, -7.6 + Math.sin(a) * d * 0.8, a] as const;
});

function Hall() {
  const boards = useMemo(() => [chalkboard("खरीद · BUY", 7), chalkboard("RING CARD", 91), chalkboard("बेच · SELL", 23)], []);
  useEffect(() => () => boards.forEach((b) => b.dispose()), [boards]);
  return (
    <>
      <mesh rotation={[Math.PI / 2, 0, 0]} position={[0, 4.5, -6.6]}>
        <planeGeometry args={[12.8, 11.2]} />
        <meshStandardMaterial color="#6f6246" roughness={0.95} />
      </mesh>
      {[-3.4, -6, -8.6].map((z) => (
        <mesh key={z} position={[0, 4.38, z]}>
          <boxGeometry args={[12.8, 0.24, 0.3]} />
          <meshStandardMaterial {...WOOD} />
        </mesh>
      ))}
      {boards.map((map, i) => (
        <group key={i} position={[(i - 1) * 3.9, 2.55, -11.9]}>
          <mesh>
            <boxGeometry args={[3.5, 2.16, 0.08]} />
            <meshStandardMaterial {...BRASS} />
          </mesh>
          <mesh position={[0, 0, 0.06]}>
            <planeGeometry args={[3.34, 2]} />
            <meshStandardMaterial map={map} roughness={0.9} emissive="#ffffff" emissiveMap={map} emissiveIntensity={0.25} />
          </mesh>
        </group>
      ))}
      {/* wooden panelling with a brass rail */}
      <mesh position={[0, 0.55, -11.92]}>
        <boxGeometry args={[12.8, 1.1, 0.12]} />
        <meshStandardMaterial {...WOOD} />
      </mesh>
      {[-6.34, 6.34].map((x) => (
        <group key={x}>
          <mesh position={[x, 0.55, -6.5]}>
            <boxGeometry args={[0.12, 1.1, 11]} />
            <meshStandardMaterial {...WOOD} />
          </mesh>
          <mesh position={[x * 0.995, 1.13, -6.5]}>
            <boxGeometry args={[0.1, 0.06, 11]} />
            <meshStandardMaterial {...BRASS} />
          </mesh>
          {[-3.6, -6, -8.4].map((z) => (
            <mesh key={z} position={[x * 0.985, 2.6, z]} rotation={[0, x < 0 ? Math.PI / 2 : -Math.PI / 2, 0]}>
              <planeGeometry args={[1.1, 1.9]} />
              <meshStandardMaterial color="#3a2c12" emissive="#f0a040" emissiveIntensity={0.55} />
            </mesh>
          ))}
        </group>
      ))}
      {/* brokers' desks with telephones */}
      {[-4.6, 4.6].flatMap((x) => [-4.4, -6.7, -9].map((z) => (
        <group key={`${x}${z}`} position={[x, 0, z]}>
          <mesh position={[0, 0.42, 0]}>
            <boxGeometry args={[1.5, 0.84, 0.8]} />
            <meshStandardMaterial {...WOOD} color="#6b4126" />
          </mesh>
          <mesh position={[x < 0 ? 0.35 : -0.35, 0.92, 0]}>
            <boxGeometry args={[0.28, 0.16, 0.24]} />
            <meshStandardMaterial color="#17110d" roughness={0.25} />
          </mesh>
          <mesh position={[x < 0 ? 0.35 : -0.35, 1.04, 0]} rotation={[0, 0, Math.PI / 2]}>
            <capsuleGeometry args={[0.045, 0.3, 4, 8]} />
            <meshStandardMaterial color="#17110d" roughness={0.25} />
          </mesh>
          <mesh position={[x < 0 ? -0.25 : 0.25, 0.86, 0.05]} rotation={[-Math.PI / 2, 0, 0.3]}>
            <planeGeometry args={[0.36, 0.5]} />
            <meshStandardMaterial color="#f1e4c6" />
          </mesh>
        </group>
      )))}
      {/* posts under the ring rail */}
      {Array.from({ length: 16 }, (_, i) => (i / 16) * Math.PI * 2).map((a) => (
        <mesh key={a} position={[Math.cos(a) * 2.6, 0.36, -8 + Math.sin(a) * 2.6]}>
          <cylinderGeometry args={[0.04, 0.05, 0.74, 8]} />
          <meshStandardMaterial {...BRASS} />
        </mesh>
      ))}
      {SLIPS.map(([x, z, turn], i) => (
        <mesh key={i} position={[x, 0.015 + i * 0.0004, z]} rotation={[-Math.PI / 2, 0, turn]}>
          <planeGeometry args={[0.2, 0.13]} />
          <meshStandardMaterial color={i % 4 ? "#f1e4c6" : "#e9c46a"} />
        </mesh>
      ))}
    </>
  );
}

function Scene({ tl }: { tl: React.RefObject<Timeline> }) {
  const left = useRef<THREE.Group>(null);
  const right = useRef<THREE.Group>(null);
  const bell = useRef<THREE.Group>(null);
  const tubes = useRef<THREE.MeshStandardMaterial[]>([]);
  const hall = useRef<THREE.PointLight>(null);
  const sun = useRef<THREE.DirectionalLight>(null);
  const [fontsReady, setFontsReady] = useState(false);
  useEffect(() => void document.fonts.load("88px Limelight").then(() => setFontsReady(true)), []);
  const board = useMemo(() => sign("THE EXCHANGE", "दलाल स्ट्रीट · 1992"), [fontsReady]);
  useEffect(() => () => board.dispose(), [board]);
  const night = useMemo(() => new THREE.Color("#16304a"), []);
  const morning = useMemo(() => new THREE.Color("#e8955a"), []);
  const sky = useMemo(() => new THREE.Color(), []);

  useFrame(({ camera, scene, clock }) => {
    const t = tl.current!;
    camera.position.set(0, t.camY, t.camZ);
    camera.lookAt(0, t.camY - 0.15, t.camZ - 10);
    sky.copy(night).lerp(morning, t.dawn * (t.camZ > 2 ? 1 : 0.15));
    scene.background = sky;
    if (left.current && right.current) {
      left.current.rotation.y = -t.door * 1.75;
      right.current.rotation.y = t.door * 1.75;
    }
    if (bell.current) bell.current.rotation.z = Math.sin(clock.elapsedTime * 17) * 0.45 * t.bell;
    const flicker = t.lights > 0 && t.lights < 1 ? (Math.sin(clock.elapsedTime * 60) > -0.2 ? 1 : 0.1) : 1;
    tubes.current.forEach((m, i) => m && (m.emissiveIntensity = t.lights > i / 9 ? 2.4 * flicker : 0));
    if (hall.current) hall.current.intensity = t.lights * 60 * flicker;
    if (sun.current) sun.current.intensity = 0.6 + t.dawn * 3.2;
  });

  return (
    <>
      <ambientLight intensity={0.65} color="#ffe6c0" />
      <hemisphereLight args={["#ffd9a0", "#1b2a24", 0.9]} />
      <directionalLight ref={sun} position={[-8, 6, 10]} color="#ffb267" />
      {/* sun behind the roofline */}
      <mesh position={[-8.6, 6.6, -6]}>
        <circleGeometry args={[1.6, 48]} />
        <meshBasicMaterial color="#ffd27a" />
      </mesh>
      {/* stepped Art Deco tower */}
      {[[11, 1.2, 5.2], [7.6, 1.1, 6.3], [4.4, 1.3, 7.45], [1.8, 1.4, 8.75]].map(([w, h, y]) => (
        <mesh key={y} position={[0, y, -0.4]}>
          <boxGeometry args={[w, h, 0.9]} />
          <meshStandardMaterial {...STONE} />
        </mesh>
      ))}
      {[[13.3, 4.66], [11.2, 5.82], [7.8, 6.87], [4.6, 8.12], [2, 9.48]].map(([w, y]) => (
        <mesh key={w} position={[0, y, 0.1]}>
          <boxGeometry args={[w, 0.09, 0.14]} />
          <meshStandardMaterial {...BRASS} />
        </mesh>
      ))}
      <mesh position={[0, 10.2, -0.4]}>
        <coneGeometry args={[0.18, 1.6, 8]} />
        <meshStandardMaterial {...BRASS} />
      </mesh>
      {/* facade around the doorway */}
      {[-4.1, 4.1].map((x) => (
        <mesh key={x} position={[x, 2.3, -0.4]}>
          <boxGeometry args={[5, 4.6, 0.8]} />
          <meshStandardMaterial {...STONE} />
        </mesh>
      ))}
      <mesh position={[0, 4.15, -0.4]}>
        <boxGeometry args={[3.2, 0.9, 0.8]} />
        <meshStandardMaterial {...STONE} />
      </mesh>
      <mesh position={[0, 5.22, 0.12]}>
        <planeGeometry args={[4.6, 0.86]} />
        <meshBasicMaterial map={board} toneMapped={false} />
      </mesh>
      {/* sunburst over the door */}
      {Array.from({ length: 13 }, (_, i) => {
        const a = (i / 12) * Math.PI;
        return (
          <mesh key={i} position={[Math.cos(a) * 0.85, 5.95 + Math.sin(a) * 0.85, 0.12]} rotation={[0, 0, a]}>
            <boxGeometry args={[i % 2 ? 0.4 : 0.7, 0.06, 0.06]} />
            <meshStandardMaterial {...BRASS} />
          </mesh>
        );
      })}
      {/* fluted columns and lit windows */}
      {[-5.4, -3.9, -2.3, 2.3, 3.9, 5.4].map((x) => (
        <mesh key={x} position={[x, 2.2, 0.25]}>
          <cylinderGeometry args={[0.24, 0.3, 4.4, 14]} />
          <meshStandardMaterial {...STONE} color="#a8946c" flatShading />
        </mesh>
      ))}
      {[-4.65, -3.1, 3.1, 4.65].flatMap((x) => [1.4, 3.1].map((y) => (
        <mesh key={`${x}${y}`} position={[x, y, 0.02]}>
          <planeGeometry args={[0.62, 1]} />
          <meshStandardMaterial color="#2a2113" emissive="#f0b429" emissiveIntensity={0.45} />
        </mesh>
      )))}
      {/* brass doors hinged at the frame */}
      {[[left, -1.6, 0.8] as const, [right, 1.6, -0.8] as const].map(([ref, hinge, offset]) => (
        <group key={hinge} ref={ref} position={[hinge, 0, 0]}>
          <mesh position={[offset, 1.85, 0]}>
            <boxGeometry args={[1.6, 3.7, 0.12]} />
            <meshStandardMaterial {...BRASS} />
          </mesh>
          {[0.8, 1.9, 3].map((y) => (
            <mesh key={y} position={[offset, y, 0.09]} rotation={[0, 0, Math.PI / 4]}>
              <boxGeometry args={[0.62, 0.62, 0.05]} />
              <meshStandardMaterial {...BRASS} color="#8a5f1f" />
            </mesh>
          ))}
        </group>
      ))}
      {/* steps and floor */}
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0, -4]}>
        <planeGeometry args={[60, 40]} />
        <meshStandardMaterial color="#2a2018" roughness={0.6} metalness={0.2} />
      </mesh>
      {/* the hall */}
      <Hall />
      <mesh position={[0, 2.25, -12]}>
        <planeGeometry args={[12.8, 4.5]} />
        <meshStandardMaterial color="#0d332c" />
      </mesh>
      {[-6.4, 6.4].map((x) => (
        <mesh key={x} position={[x, 2.25, -6.5]} rotation={[0, x < 0 ? Math.PI / 2 : -Math.PI / 2, 0]}>
          <planeGeometry args={[11, 4.5]} />
          <meshStandardMaterial color="#0b2a24" />
        </mesh>
      ))}
      {Array.from({ length: 9 }, (_, i) => (
        <mesh key={i} position={[((i % 3) - 1) * 2.6, 4.1, -2.6 - Math.floor(i / 3) * 2.6]} rotation={[0, 0, Math.PI / 2]}>
          <capsuleGeometry args={[0.05, 1.4, 4, 8]} />
          <meshStandardMaterial ref={(m) => void (m && (tubes.current[i] = m))} color="#dfeee6" emissive="#eafff2" emissiveIntensity={0} />
        </mesh>
      ))}
      <pointLight ref={hall} position={[0, 3.4, -5]} intensity={0} color="#e8fff0" />
      {/* trading ring rail */}
      <mesh position={[0, 0.75, -8]} rotation={[-Math.PI / 2, 0, 0]}>
        <torusGeometry args={[2.6, 0.09, 12, 60]} />
        <meshStandardMaterial {...BRASS} />
      </mesh>
      <group ref={bell} position={[0, 3.6, -7.4]}>
        <mesh position={[0, -0.45, 0]}>
          <cylinderGeometry args={[0.14, 0.52, 0.7, 24, 1, true]} />
          <meshStandardMaterial {...BRASS} side={THREE.DoubleSide} />
        </mesh>
        <mesh position={[0, -0.86, 0]}>
          <sphereGeometry args={[0.11, 12, 12]} />
          <meshStandardMaterial {...BRASS} />
        </mesh>
      </group>
    </>
  );
}

const supported = () => !!document.createElement("canvas").getContext("webgl2");

export default function Opening() {
  const set = useStore((s) => s.set);
  const reduce = useStore((s) => s.prefs.reduceMotion);
  const tl = useRef<Timeline>({ camZ: 17, camY: 3.6, door: 0, dawn: 0, lights: 0, bell: 0 });
  const root = useRef<HTMLDivElement>(null);
  const finished = useRef(false);

  const finish = useRef(() => {
    if (finished.current) return;
    finished.current = true;
    void act("/api/intro", { opening: true }).finally(() => set({ opening: false }));
  }).current;

  useEffect(() => {
    if (reduce || !supported()) {
      finish();
      return;
    }
    const t = tl.current;
    const line = gsap.timeline({ onComplete: finish });
    line
      .to(t, { dawn: 1, duration: 1.6, ease: "sine.out" }, 0)
      .to(t, { camZ: 6.5, camY: 2.3, duration: 2.2, ease: "power2.inOut" }, 0.5)
      .to(t, { door: 1, duration: 1.1, ease: "power2.inOut" }, 2.1)
      .to(t, { camZ: -1.6, camY: 2.1, duration: 1.6, ease: "power1.in" }, 2.7)
      .to(t, { lights: 1, duration: 1, ease: "none" }, 3.3)
      .call(() => play("bell"), [], 4.0)
      .to(t, { bell: 1, duration: 0.2 }, 4.0)
      .to(root.current, { opacity: 0, duration: 0.45 }, 4.55);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && finish();
    window.addEventListener("keydown", onKey);
    return () => {
      line.kill();
      window.removeEventListener("keydown", onKey);
    };
  }, [finish, reduce]);

  if (reduce || !supported()) return null;
  return (
    <div ref={root} className="fixed inset-0 z-[70] bg-ink" data-testid="opening">
      <Canvas camera={{ fov: 46, position: [0, 3.6, 17] }} dpr={[1, 1.5]}>
        <Scene tl={tl} />
        <EffectComposer multisampling={0}>
          <Bloom intensity={0.7} luminanceThreshold={0.7} mipmapBlur />
        </EffectComposer>
      </Canvas>
      <p className="title pointer-events-none absolute left-1/2 top-6 m-0 -translate-x-1/2 whitespace-nowrap rounded-sm border border-brass bg-ink/90 px-5 py-1 text-3xl text-cream [text-shadow:0_2px_12px_#000]">
        Dalal Pilot ’92
      </p>
      <button type="button" className="btn absolute bottom-6 right-6" autoFocus onClick={finish}>Skip opening</button>
    </div>
  );
}
