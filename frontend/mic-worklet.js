// Runs in the 16 kHz mic AudioContext: packs audio into 512-sample int16 frames.
class MicCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buf = new Int16Array(512);
    this.n = 0;
    this.sq = 0;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      const s = Math.max(-1, Math.min(1, ch[i]));
      this.buf[this.n++] = s * 32767;
      this.sq += s * s;
      if (this.n === 512) {
        const out = this.buf;
        this.port.postMessage({ pcm: out.buffer, rms: Math.sqrt(this.sq / 512) }, [out.buffer]);
        this.buf = new Int16Array(512);
        this.n = 0;
        this.sq = 0;
      }
    }
    return true;
  }
}
registerProcessor('mic-capture', MicCapture);
