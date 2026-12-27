class VoxaidePcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.chunk = new DataView(new ArrayBuffer(4096));
    this.offset = 0;
    this.port.onmessage = () => {
      this.flush();
      this.port.postMessage("end");
    };
  }

  flush() {
    if (!this.offset) return;
    const buffer = this.chunk.buffer.slice(0, this.offset);
    this.port.postMessage(buffer, [buffer]);
    this.offset = 0;
  }

  process(inputs) {
    const samples = inputs[0]?.[0];
    if (samples) {
      for (const sample of samples) {
        this.chunk.setInt16(this.offset, Math.max(-1, Math.min(1, sample)) * 32767, true);
        this.offset += 2;
        if (this.offset === this.chunk.byteLength) this.flush();
      }
    }
    return true;
  }
}

registerProcessor("voxaide-pcm", VoxaidePcmCapture);
