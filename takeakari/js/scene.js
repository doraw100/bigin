// 竹あかりの立体プレビュー(WebGL2)。使えない環境では glow.js の 2D 描画に切り替わる
//
// 1 枚の四角形に、光線と円筒の交点を計算して描く。ポリゴンは使わない。
//   ・穴はトンネルとして扱う(竹の厚み T)。見る角度で、内壁・奥の壁・炎が見え方を変える
//   ・地面には、炎から穴を通った光が落ちる。ぬれた石のように、竹のあかりも少し映る
// 長さは mm。竹の軸が y 軸、地面が y=0、正面が +z。

import { LIGHTS, lightAt, drawBamboo } from './glow.js';

const FOOT = 40; // 地面から型紙の下端まで
const VERT = `#version 300 es
in vec2 p; void main(){ gl_Position = vec4(p, 0., 1.); }`;

// 明るさ 0〜8 を 8bit に詰める(暗いところほど細かく)
const PACK = `
vec4 pack(vec3 c){ return vec4(sqrt(clamp(c, 0., 8.) / 8.), 1.); }
vec3 open(vec4 c){ return c.rgb * c.rgb * 8.; }`;

const MAIN = `#version 300 es
precision highp float; precision highp int;
out vec4 o;
uniform vec2 uRes; uniform vec4 uCam; // 目の高さ, 距離, 見る高さ, 画面の高さが何 mm にあたるか
uniform float uTurn, uR, uPow, uTime, uTop, uHue;
uniform vec3 uFire; uniform vec2 uPat; // uPat = 型紙の幅と高さ
uniform vec3 uCore, uMid, uHalo;
uniform sampler2D uId, uHole;
const float T = 8., FOOT = ${FOOT}., CUT = .55;
${PACK}
float hash(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float noise(vec2 p){ vec2 i = floor(p), f = fract(p); f = f * f * (3. - 2. * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y); }
vec3 turnY(vec3 v, float a){ float c = cos(a), s = sin(a); return vec3(c * v.x + s * v.z, v.y, c * v.z - s * v.x); }
vec3 hue(float h){ return clamp(abs(fract(h + vec3(0., .667, .333)) * 6. - 3.) - 1., 0., 1.); }
// 高さによる光の色(虹色のとき)
void tint(float y, out vec3 core, out vec3 mid, out vec3 halo){
  core = uCore; mid = uMid; halo = uHalo;
  if (uHue > .5) { vec3 h = hue(clamp(1. - (y - FOOT) / uPat.y, 0., 1.) * .86); core = mix(vec3(1), h, .25); mid = mix(vec3(1), h, .7); halo = h; }
}
// 円筒面の点 → 型紙の座標
vec2 toPat(vec3 p){ return vec2(atan(p.x, p.z) * uR + uPat.x * .5, uPat.y - (p.y - FOOT)); }
// いちばん近い穴。xy=中心, z=半径(なければ負), w=灯り具合(0〜1)
vec4 holeAt(vec2 q){
  if (q.x < 0. || q.y < 0. || q.x >= uPat.x || q.y >= uPat.y) return vec4(0, 0, -99, 0);
  int id = int(texelFetch(uId, ivec2(q * 2.), 0).r * 255. + .5);
  if (id == 0) return vec4(0, 0, -99, 0);
  vec4 h = texelFetch(uHole, ivec2(id, 0), 0);
  h.w = smoothstep(0., .55, uTime - h.w) * (1. + .9 * exp(-max(uTime - h.w, 0.) * 2.4)); // 灯った瞬間は少し明るい
  return h;
}
// 竹の内側の明るさ。炎に近いほど明るい
float inside(float y){ float d = (y - uFire.y) / 95.; return .62 + 1.15 / (1. + d * d); }

// 竹に当たった光線の色。px = 1 画素が何 mm か
vec3 bamboo(vec3 ro, vec3 rd, float t, float px, vec3 view){
  vec3 p = ro + rd * t, N = vec3(p.x, 0, p.z) / uR, core, mid, halo;
  tint(p.y, core, mid, halo);
  vec2 q = toPat(p);
  vec4 h = holeAt(q);
  float dist = length(q - h.xy) - h.z, on = h.z > 0. ? 1. : 0.;
  // 皮：たての繊維と節
  float a = atan(p.x, p.z) * uR, n = noise(vec2(a * 1.1, p.y * .012)) * .6 + noise(vec2(a * 4.3, p.y * .03)) * .4;
  vec3 skin = mix(vec3(.050, .068, .030), vec3(.112, .128, .058), n) * (.86 + .28 * noise(vec2(a * .12, p.y * .02 + 7.)));
  float ring = 0., lip = 0.;
  for (int i = 0; i < 2; i++) { float k = p.y - (i == 0 ? 24. : FOOT + uPat.y + 11.); ring += exp(-k * k / 2.4); lip += exp(-(k - 2.9) * (k - 2.9) / 3.4) + .6 * exp(-(k + 2.6) * (k + 2.6) / 3.); }
  skin = skin * (1. - .75 * min(ring, 1.)) + vec3(.13, .135, .085) * lip * .35;
  vec3 Nw = turnY(N, uTurn);
  float moon = max(dot(Nw, normalize(vec3(-.72, .3, .5))), 0.), rim = pow(1. - abs(dot(Nw, view)), 3.);
  vec3 col = skin * (vec3(.10, .13, .15) + vec3(.60, .82, 1.) * moon * .44) + vec3(.09, .15, .19) * rim * (.10 + .55 * max(-Nw.x, 0.));
  col += skin * halo * uPow * (1.9 * exp(-p.y / 30.) + .035);         // 地面からの照り返し
  col += on * h.w * halo * uPow * (.10 * exp(-max(dist, 0.) / 1.5) + .03 * exp(-max(dist, 0.) / 5.)); // 穴のまわりのにじみ
  if (on < .5 || dist > px) return col;
  // 穴の中：トンネルの壁に当たるか、通り抜けて奥まで見えるか
  vec3 U = vec3(N.z, 0, -N.x);
  float dn = max(-dot(rd, N), .04);
  vec2 off = q - h.xy, m = vec2(dot(rd, U), -rd.y) / dn;
  float aa = dot(m, m) + 1e-5, bb = dot(off, m), cc = dot(off, off) - h.z * h.z;
  float z = (-bb + sqrt(max(bb * bb - aa * min(cc, 0.), 0.))) / aa;
  float fl = length(cross(rd, vec3(uFire.x, uFire.y, uFire.z) - ro)), lit = inside(p.y);
  vec3 through = mix(mid, core, .35) * lit * 1.55 + core * 5. * exp(-fl * fl / 90.) + mid * 1.3 * exp(-fl / 26.);
  float k = clamp(z / T, 0., 1.);
  vec3 wall = mix(halo * .55, mix(mid, core, k * .6) * 1.65, k * k * .75 + .25) * lit;
  vec3 light = mix(wall, through, smoothstep(.86, 1.06, z / T)) * uPow * h.w + vec3(.012, .012, .008);
  return mix(col, light, smoothstep(px * .75, -px * .75, dist));
}

vec3 sky(vec3 d){
  float e = d.y, x = d.x / max(-d.z, .2);
  vec3 c = mix(vec3(.020, .035, .038), vec3(.003, .007, .010), smoothstep(-.04, .28, e)); // 低いところに夜霧
  c += vec3(.017, .028, .030) * exp(-pow(length(vec2(x + .19, e - .16)) / .17, 2.)); // 月明かり
  for (int i = 0; i < 15; i++) { // 奥の竹林。遠いものから順に
    float f = float(i), near = f / 14., cx = (hash(vec2(f, 1.7)) - .5) * 1.5, w = mix(.0045, .0155, near * near);
    float lean = (hash(vec2(f, 5.3)) - .5) * .16, u = (x - cx - e * lean) / w, m = smoothstep(1., .72, abs(u));
    float seg = fract(e * mix(7., 3.2, near) + f * .37), joint = smoothstep(.035, 0., min(seg, 1. - seg));
    vec3 far = vec3(.017, .029, .031), body = mix(far, vec3(.006, .011, .011), near) + vec3(.034, .052, .052) * near * pow(max(0., -u * .5 + .42), 2.5);
    c = mix(c, body * (1. - .45 * joint) * mix(1., .55, smoothstep(.02, .3, e)), m * (.45 + .5 * near));
  }
  return c;
}

void main(){
  vec2 uv = (gl_FragCoord.xy - .5 * uRes) / uRes.y; // 画面の高さ = 1
  vec3 eye = vec3(0, uCam.x, uCam.y), f = normalize(vec3(0, uCam.z, 0) - eye), rx = normalize(cross(f, vec3(0, 1, 0))), up = cross(rx, f);
  float zoom = uCam.w / length(vec3(0, uCam.z, 0) - eye);
  vec3 d = normalize(f + (rx * uv.x + up * uv.y) * zoom);
  vec3 ro = turnY(eye, -uTurn), rd = turnY(d, -uTurn), cn = normalize(vec3(0, 1, CUT));
  float ck = dot(vec3(0, uTop, 0), cn), Ri = uR - T, A = dot(rd.xz, rd.xz), B = dot(ro.xz, rd.xz), C = dot(ro.xz, ro.xz);
  float D = B * B - A * (C - uR * uR), Di = B * B - A * (C - Ri * Ri), edge = 1., t = 1e9;
  float px = uCam.w / uRes.y, s1 = Di > 0. ? (-B + sqrt(Di)) / A : 0.;
  int what = 0;
  if (D > 0.) {
    float t0 = (-B - sqrt(D)) / A, tp = (ck - dot(ro, cn)) / dot(rd, cn);
    vec3 p0 = ro + rd * t0;
    if (p0.y > 0. && dot(p0, cn) < ck) { t = t0; what = 1; }
    if (dot(rd, cn) < 0. && tp > 0. && tp < t) { float r = length((ro + rd * tp).xz); if (r < uR && r > Ri) { t = tp; what = 2; } }
    if (what == 0 && Di > 0. && dot(p0, cn) >= ck && dot(ro + rd * s1, cn) < ck) { t = s1; what = 3; }
    edge = clamp(sqrt(D) / uR / sqrt(A) / sqrt(max(px * 2.2 / uR, 1e-4)), 0., 1.); // 輪郭のギザギザを消す
  }
  vec3 col, core, mid, halo;
  tint(FOOT + uPat.y * .4, core, mid, halo);
  // 背景と地面
  if (d.y < 0.) {
    float tg = -eye.y / d.y; vec3 g = ro + rd * tg, gw = eye + d * tg;
    float rho = length(g.xz), fog = exp(-max(length(gw.xz) - 160., 0.) / 420.), n = noise(gw.xz * .045) * .55 + noise(gw.xz * .17) * .3 + noise(gw.xz * .6) * .15;
    vec3 stone = mix(vec3(.040, .044, .043), vec3(.088, .090, .083), n);
    vec3 L = vec3(.05, .075, .09);
    if (rho > uR) {
      float ang = texelFetch(uHole, ivec2(int(mod(atan(g.x, g.z) / 6.28318 + 1., 1.) * 255.), 1), 0).x;
      float fall = uR * uR / (rho * rho);
      L += halo * uPow * (ang * (5.2 * fall * (1. - .55 * fall) + .06) + .16 * fall);
      // 炎 → 穴 → 地面。遠いほどぼける
      float yl = uTop - 34., y = yl * (1. - uR / rho); vec3 Q = vec3(g.x * uR / rho, y, g.z * uR / rho);
      vec2 q = toPat(Q + vec3(uFire.x, 0, uFire.z) * (1. - uR / rho) * .6); vec4 h = holeAt(q);
      if (h.z > 0.) {
        float w = 5.2 * (1. - uR / rho) + .5, dq = length(q - h.xy) - h.z, dist = length(vec2(rho, yl)); vec3 c2, m2, h2; tint(Q.y, c2, m2, h2);
        L += m2 * uPow * h.w * 9.5 * smoothstep(w * .5, -w * .5, dq) * min(1., pow(h.z / (h.z + w * .32), 2.)) * pow(yl / dist, 3.);
      }
      L *= 1. - .85 * exp(-(rho - uR) / 5.);
    }
    col = mix(sky(vec3(d.x, .0, d.z)), stone * L * (2. + n), fog);
    // ぬれた石への映り込み
    vec3 rr = vec3(rd.x, -rd.y, rd.z), g2 = g + vec3(noise(gw.xz * .5) - .5, 0, noise(gw.zx * .5) - .5) * 3.5;
    float A2 = dot(rr.xz, rr.xz), B2 = dot(g2.xz, rr.xz), D2 = B2 * B2 - A2 * (dot(g2.xz, g2.xz) - uR * uR);
    if (D2 > 0. && rho > uR) {
      float t2 = (-B2 - sqrt(D2)) / A2; vec3 p2 = g2 + rr * t2;
      if (t2 > 0. && dot(p2, cn) < ck) {
        vec2 q = toPat(p2); vec4 h = holeAt(q); vec3 c2, m2, h2; tint(p2.y, c2, m2, h2);
        float soft = 1.2 + t2 * .018, dq = length((q - h.xy) * vec2(1., .55)) - h.z * .8;
        float wet = .10 + .55 * pow(1. - abs(rd.y), 4.);
        col = mix(col, col * .55, .5);
        if (h.z > 0.) col += (m2 * 1.5 + c2 * .3) * uPow * h.w * inside(p2.y) * wet * smoothstep(soft, -soft, dq) * exp(-t2 / 240.) * (.55 + .45 * n);
      }
    }
  } else col = sky(d);
  vec3 back = col;
  if (what == 1) col = bamboo(ro, rd, t, px * .9, -d);
  else if (what == 2) { // 切り口
    vec3 p = ro + rd * t; float g = noise(p.xz * 1.6), r = length(p.xz);
    col = mix(vec3(.21, .18, .10), vec3(.30, .26, .16), g) * (vec3(.17, .23, .27) + halo * uPow * .55 * smoothstep(uR, Ri, r));
  } else if (what == 3) { // 口からのぞく内側
    vec3 p = ro + rd * t; float down = uTop - p.y;
    col = mix(vec3(.17, .15, .09), vec3(.24, .21, .13), noise(vec2(atan(p.x, p.z) * 18., p.y * .05))) * (vec3(.05, .07, .08) + (halo * .9 + mid * .5) * uPow * (.10 + 1.15 * smoothstep(-10., 150., down)));
  }
  if (what > 0) col = mix(back, col, edge);
  // 竹のまわりの、かすかな光のもや
  float ax = abs(uv.x) * uCam.w; vec3 mist = halo * uPow * .035 * exp(-ax / 120.) * smoothstep(-.52, -.1, uv.y) * smoothstep(.55, -.2, uv.y);
  col += mist;
  col += (hash(gl_FragCoord.xy + fract(uTime)) - .5) * .0022;
  o = pack(max(col, 0.));
}`;

const BLUR = `#version 300 es
precision highp float; out vec4 o; uniform sampler2D uA; uniform vec2 uStep; uniform float uCut;
${PACK}
void main(){ vec2 s = 1. / vec2(textureSize(uA, 0)), uv = gl_FragCoord.xy * uStep.y * s; vec3 c = vec3(0);
  if (uStep.x < 0.) { // 縮小しながら明るいところだけ取り出す
    for (int i = 0; i < 4; i++) for (int j = 0; j < 4; j++) c += max(open(texture(uA, uv + (vec2(i, j) - 1.5) * s * uStep.y * .25)) - uCut, 0.); o = pack(c / 16.); return; }
  float w[5] = float[](.227, .194, .121, .054, .016); vec2 d = uStep.x > .5 ? vec2(s.x, 0) : vec2(0, s.y);
  c = open(texture(uA, uv)) * w[0]; for (int i = 1; i < 5; i++) c += (open(texture(uA, uv + d * float(i) * 1.35)) + open(texture(uA, uv - d * float(i) * 1.35))) * w[i];
  o = pack(c); }`;

const MIX = `#version 300 es
precision highp float; out vec4 o; uniform sampler2D uA, uB, uC; uniform vec2 uRes;
${PACK}
void main(){ vec2 uv = gl_FragCoord.xy / uRes; vec3 c = open(texture(uA, uv)) + open(texture(uB, uv)) * .62 + open(texture(uC, uv)) * .85;
  c *= 1. - .34 * pow(length((uv - vec2(.5, .46)) * vec2(1.05, .95)) * 1.35, 3.);
  c = (c * (2.51 * c + .03)) / (c * (2.43 * c + .59) + .14); o = vec4(pow(clamp(c, 0., 1.), vec3(1. / 2.2)), 1.); }`;

export class Scene {
  constructor(canvas) {
    this.cv = canvas;
    this.o = { holes: [], W: 200, H: 260, dia: 100, light: 'candle' };
    this.turn = 0; this.vel = 0; this.power = 1; this.goal = 1; this.time = 0; this.quality = 1; this.frames = 0;
    this.still = matchMedia('(prefers-reduced-motion: reduce)').matches;
    this.gl = canvas.getContext('webgl2', { alpha: false, antialias: false, depth: false, stencil: false, powerPreference: 'low-power' });
    if (this.gl) try { this.setup(); } catch (e) { console.warn(e); this.gl = null; }
    if (!this.gl) this.flat = canvas.getContext('2d') ? canvas : this.swap();
    canvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); this.lost = true; });
    canvas.addEventListener('webglcontextrestored', () => { this.lost = false; this.setup(); this.upload(); this.dirty = true; });
    this.dirty = true;
    this.tick = this.tick.bind(this);
  }
  swap() { const c = this.cv.cloneNode(); this.cv.replaceWith(c); this.cv = c; return c; } // WebGL を試した canvas は 2D に使えない
  setup() {
    const gl = this.gl;
    const make = (src) => {
      const p = gl.createProgram();
      for (const [t, s] of [[gl.VERTEX_SHADER, VERT], [gl.FRAGMENT_SHADER, src]]) {
        const h = gl.createShader(t); gl.shaderSource(h, s); gl.compileShader(h);
        if (!gl.getShaderParameter(h, gl.COMPILE_STATUS) && !gl.isContextLost()) throw new Error(gl.getShaderInfoLog(h));
        gl.attachShader(p, h);
      }
      gl.bindAttribLocation(p, 0, 'p'); gl.linkProgram(p);
      if (!gl.getProgramParameter(p, gl.LINK_STATUS) && !gl.isContextLost()) throw new Error(gl.getProgramInfoLog(p));
      const u = {};
      for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) { const n = gl.getActiveUniform(p, i).name; u[n] = gl.getUniformLocation(p, n); }
      return { p, u };
    };
    this.main = make(MAIN); this.blur = make(BLUR); this.mix = make(MIX);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    const tex = (f) => { const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t); for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, f], [gl.TEXTURE_MAG_FILTER, f], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v); return t; };
    this.idTex = tex(gl.NEAREST); this.holeTex = tex(gl.NEAREST);
    this.buf = Array.from({ length: 5 }, () => ({ t: tex(gl.LINEAR), f: gl.createFramebuffer(), w: 0, h: 0 }));
    this.size = '';
  }
  /** 図案・竹の太さ・光の色を変える。{holes,W,H,dia,light} の一部だけでもよい。this.instant が真なら、新しい穴もすぐ灯す */
  set(o) { Object.assign(this.o, o); if (this.gl && (o.holes || o.W || o.dia)) this.upload(); this.dirty = true; this.wake(); }
  /** 次の図案を、はじめの穴から灯し直す */
  relight() { this.born = []; }
  /** 正面へゆっくり向ける */
  face(a = 0) { this.vel = 0; if (this.still) this.turn = a; else this.aim = a; this.dirty = true; this.wake(); }
  upload() {
    const gl = this.gl, { holes, W, H, dia } = this.o, w = Math.ceil(W * 2), h = Math.ceil(H * 2), ids = new Uint8Array(w * h), near = new Float32Array(w * h).fill(9);
    const data = new Float32Array(256 * 2 * 4), R = dia / 2, old = this.born || [], fresh = [];
    const quick = this.still || this.instant; // 大きさを変えている間などは、すぐに全部灯す
    let wait = 0;
    this.born = holes.slice(0, 254).map((o) => { // 前からある穴は灯ったまま、新しい穴は順番に灯す
      const was = old.find((q) => Math.abs(q.x - o.x) < 1.6 && Math.abs(q.y - o.y) < 1.6), q = { x: o.x, y: o.y, t: was ? was.t : quick ? -9 : this.time + 0.05 + wait };
      if (!was) { fresh.push(q); wait += 0.03; }
      return q;
    });
    if (wait > 1.6) fresh.forEach((q, i) => { q.t = quick ? -9 : this.time + 0.05 + (i / fresh.length) * 1.6; });
    if (!quick) this.lit = this.time + Math.min(wait, 1.6) + 1.6;
    holes.slice(0, 254).forEach((o, i) => { // それぞれの画素に、いちばん近い穴の番号を書く
      const r = o.d / 2, reach = r + 9;
      data.set([o.x, o.y, r, this.born[i].t], (i + 1) * 4);
      for (let y = Math.max(0, Math.floor((o.y - reach) * 2)); y < Math.min(h, (o.y + reach) * 2); y++) for (let x = Math.max(0, Math.floor((o.x - reach) * 2)); x < Math.min(w, (o.x + reach) * 2); x++) {
        const d = Math.hypot((x + 0.5) / 2 - o.x, (y + 0.5) / 2 - o.y) - r;
        if (d < near[y * w + x]) { near[y * w + x] = d; ids[y * w + x] = i + 1; }
      }
    });
    for (let a = 0; a < 256; a++) { // 向きごとの、もれる光の量
      let s = 0;
      for (const o of holes) { const c = Math.cos((a / 255) * 2 * Math.PI - (o.x - W / 2) / R); if (c > 0) s += c * c * o.d * o.d * (0.5 + 0.8 * (o.y / H)); }
      data[(256 + a) * 4] = Math.min(1.6, s / 2600);
    }
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    gl.bindTexture(gl.TEXTURE_2D, this.idTex); gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, w, h, 0, gl.RED, gl.UNSIGNED_BYTE, ids);
    gl.bindTexture(gl.TEXTURE_2D, this.holeTex); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32F, 256, 2, 0, gl.RGBA, gl.FLOAT, data);
  }
  resize(w, h) {
    const key = w + 'x' + h;
    if (this.size === key) return;
    this.size = key;
    const gl = this.gl;
    this.buf.forEach((b, i) => {
      const k = [1, 4, 4, 16, 16][i];
      b.w = Math.max(2, Math.ceil(w / k)); b.h = Math.max(2, Math.ceil(h / k));
      gl.bindTexture(gl.TEXTURE_2D, b.t); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, b.w, b.h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      gl.bindFramebuffer(gl.FRAMEBUFFER, b.f); gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, b.t, 0);
    });
  }
  /** 1 枚描く。w,h は画素数 */
  render(w, h) {
    const { W, H, dia, light } = this.o, L = LIGHTS[light] || LIGHTS.candle, t = this.time;
    const f = L.flicker && !this.still ? 0.93 + 0.05 * Math.sin(t * 9.1) * Math.sin(t * 5.3 + 1) + 0.05 * Math.sin(t * 2.3) * Math.sin(t * 3.7) + 0.02 * Math.sin(t * 23) : 1;
    if (!this.gl) { drawBamboo(this.cv, { ...this.o, turn: this.turn, power: this.power * f }); return; }
    const gl = this.gl, R = dia / 2, top = FOOT + H + 24 + R * 0.55, high = top + R * 0.55, u = this.main.u;
    this.resize(w, h);
    const span = Math.max((high + 58) / 0.97, ((dia * 1.55) / w) * h); // 画面の高さに収める長さ(mm)
    const d = lightAt(light, 0.5), c = (v) => v.map((x) => Math.pow(x / 255, 2.2));
    const bind = (loc, tex, n) => { gl.activeTexture(gl.TEXTURE0 + n); gl.bindTexture(gl.TEXTURE_2D, tex); gl.uniform1i(loc, n); };
    const go = (b, x, y) => { gl.bindFramebuffer(gl.FRAMEBUFFER, b); gl.viewport(0, 0, x, y); gl.drawArrays(gl.TRIANGLES, 0, 3); };
    gl.useProgram(this.main.p);
    gl.uniform2f(u.uRes, w, h); gl.uniform4f(u.uCam, high * 0.66, 900, high / 2 - 18, span);
    gl.uniform1f(u.uTurn, this.turn); gl.uniform1f(u.uR, R); gl.uniform1f(u.uPow, this.power * f); gl.uniform1f(u.uTime, t); gl.uniform1f(u.uTop, top); gl.uniform1f(u.uHue, L.hue ? 1 : 0);
    gl.uniform3f(u.uFire, L.flicker && !this.still ? Math.sin(t * 2.1) * 1.6 + Math.sin(t * 6.7) * 0.8 : 0, FOOT + 34, L.flicker && !this.still ? Math.sin(t * 1.7 + 2) * 1.6 : 0);
    gl.uniform2f(u.uPat, W, H); gl.uniform3fv(u.uCore, c(d.core)); gl.uniform3fv(u.uMid, c(d.mid)); gl.uniform3fv(u.uHalo, c(d.halo));
    bind(u.uId, this.idTex, 0); bind(u.uHole, this.holeTex, 1);
    const [a, b, b2, e, e2] = this.buf;
    go(a.f, w, h);
    gl.useProgram(this.blur.p);
    const v = this.blur.u, step = (from, to, x, y, cut = 0) => { bind(v.uA, from.t, 0); gl.uniform2f(v.uStep, x, y); gl.uniform1f(v.uCut, cut); go(to.f, to.w, to.h); };
    step(a, b, -1, 4, 0.35); step(b, b2, 1, 1); step(b2, b, 0, 1);
    step(b, e, -1, 4); step(e, e2, 1, 1); step(e2, e, 0, 1);
    gl.useProgram(this.mix.p);
    bind(this.mix.u.uA, a.t, 0); bind(this.mix.u.uB, b.t, 1); bind(this.mix.u.uC, e.t, 2); gl.uniform2f(this.mix.u.uRes, w, h);
    go(null, w, h);
  }
  fit() { // 表示の大きさに合わせる(重い端末では画素を減らす)
    const r = this.cv.getBoundingClientRect(), k = Math.min(devicePixelRatio || 1, 2) * this.quality;
    const s = Math.min(k, Math.sqrt(1.5e6 / Math.max(1, r.width * r.height))), w = Math.max(2, Math.round(r.width * s)), h = Math.max(2, Math.round(r.height * s));
    if (this.cv.width !== w || this.cv.height !== h) { this.cv.width = w; this.cv.height = h; this.dirty = true; }
    return r.width > 0;
  }
  wake() { if (this.on && !this.raf) { this.last = 0; this.raf = requestAnimationFrame(this.tick); } }
  start() { this.on = true; this.wake(); }
  stop() { this.on = false; cancelAnimationFrame(this.raf); this.raf = 0; }
  tick(now) {
    this.raf = 0;
    if (!this.on) return;
    const dt = this.last ? Math.min(0.1, (now - this.last) / 1000) : 0.016;
    const swing = this.sway && !this.still && !this.drag && this.aim == null && Math.abs(this.vel) < 0.02;
    const busy = swing || Math.abs(this.vel) > 0.001 || this.aim != null || Math.abs(this.goal - this.power) > 0.004 || (!this.still && this.time < this.lit);
    const lively = busy || (!this.still && LIGHTS[this.o.light]?.flicker);
    if (this.last && now - this.last < (busy ? 15 : 44) && !this.drag) { this.raf = requestAnimationFrame(this.tick); return; } // 炎のゆらぎだけなら、毎秒 20 枚ほどで十分
    this.last = now; this.time += dt;
    this.power += (this.goal - this.power) * Math.min(1, dt * (this.still ? 99 : 2.6));
    if (this.aim != null) { this.turn += (this.aim - this.turn) * Math.min(1, dt * 3.2); if (Math.abs(this.aim - this.turn) < 0.002) { this.turn = this.aim; this.aim = null; } }
    else if (swing) { this.rest = Math.max(0, (this.rest || 0) - dt); if (!this.rest) { this.phase = (this.phase || 0) + dt * 0.45; this.turn += (Math.sin(this.phase) * 0.95 - this.turn) * Math.min(1, dt * 0.9); } } // 眺める画面では、ゆっくり左右に揺らす
    else if (!this.drag) { this.turn += this.vel * dt; this.vel *= Math.pow(0.05, dt); if (Math.abs(this.vel) <= 0.001) this.vel = 0; }
    if (this.fit() && !this.lost && (lively || this.dirty || this.drag)) {
      this.dirty = false;
      const a = performance.now();
      this.render(this.cv.width, this.cv.height);
      if (this.gl && busy && this.frames++ > 8) { this.cost = (this.cost || 20) * 0.92 + Math.min(200, dt * 1000) * 0.08; if (this.cost > 58 && this.quality > 0.45) { this.quality *= 0.8; this.cost = 30; this.frames = 0; } }
      if (!this.gl && performance.now() - a > 60) this.quality = Math.max(0.4, this.quality * 0.85);
    }
    if (lively || this.dirty || this.drag) this.raf = requestAnimationFrame(this.tick);
  }
  /** 書き出し用の画像(PNG の Blob) */
  async picture(w, h) {
    const cv = this.cv, ow = cv.width, oh = cv.height, p = this.power, t = this.time;
    this.power = 1; this.time = Math.max(t, (this.lit || 0) + 1); cv.width = w; cv.height = h;
    this.render(w, h);
    const copy = document.createElement('canvas'); copy.width = w; copy.height = h; copy.getContext('2d').drawImage(cv, 0, 0);
    this.power = p; this.time = t; cv.width = ow; cv.height = oh; this.dirty = true; this.wake();
    return new Promise((ok) => copy.toBlob(ok, 'image/png'));
  }
}
