// Makes GPT-Live's voice sound younger on the phone, just before it is played.
// A small pitch shifter: two read heads glide through the last ~40 ms of sound at `ratio`
// times the normal speed, crossfading so the jumps are not heard. Reading faster raises the
// pitch and the formants (the "size" of the voice) together, as a child's voice is higher
// and smaller than an adult's. Delay: about 20 ms on average. ratio 1 = unchanged.
class VoiceFx extends AudioWorkletProcessor {
  static get parameterDescriptors() {
    return [{ name: "ratio", defaultValue: 1, minValue: 0.5, maxValue: 2, automationRate: "k-rate" }];
  }

  constructor() {
    super();
    this.window = Math.round(sampleRate * 0.04);        // 40 ms
    this.buf = new Float32Array(this.window * 4);
    this.w = 0;
    this.phase = 0;
  }

  process(inputs, outputs, params) {
    const inp = inputs[0] && inputs[0][0];
    const out = outputs[0];
    const ratio = params.ratio[0];
    const N = this.window, L = this.buf.length, buf = this.buf;
    for (let i = 0; i < out[0].length; i++) {
      buf[this.w] = inp ? inp[i] : 0;
      let y;
      if (Math.abs(ratio - 1) < 1e-3) {
        y = buf[this.w];
      } else {
        // the delay (0..N samples) changes by (1 - ratio) every sample
        this.phase = (this.phase + (1 - ratio) / N + 1) % 1;
        y = 0;
        for (let k = 0; k < 2; k++) {
          const p = (this.phase + k * 0.5) % 1;
          let r = this.w - p * N;
          if (r < 0) r += L;
          const i0 = Math.floor(r), f = r - i0;
          const a = buf[i0 % L], b = buf[(i0 + 1) % L];
          const g = Math.sin(Math.PI * p);                // 0 where the head jumps
          y += (a + (b - a) * f) * g * g;                 // sin^2 + cos^2 = 1: no jumps in loudness
        }
        y *= 1.3;  // the two heads partly cancel: about as loud as the original again
      }
      this.w = (this.w + 1) % L;
      for (const ch of out) ch[i] = y;
    }
    return true;
  }
}

registerProcessor("voice-fx", VoiceFx);
