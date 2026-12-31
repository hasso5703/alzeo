class Microphone extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frame = new Int16Array(512);
    this.i = 0;
  }
  process(inputs) {
    const channel = inputs[0]?.[0];
    if (channel)
      for (const v of channel) {
        this.frame[this.i++] = Math.trunc(Math.max(-1, Math.min(1, v)) * 32767);
        if (this.i === 512) {
          this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
          this.frame = new Int16Array(512);
          this.i = 0;
        }
      }
    return true;
  }
}
registerProcessor('voice-input', Microphone);
