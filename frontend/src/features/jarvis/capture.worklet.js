// Runs on the audio thread: hands the microphone's samples to the page in blocks of 2048.
class Capture extends AudioWorkletProcessor {
  block = new Float32Array(2048);
  at = 0;
  process([input]) {
    for (const sample of input[0] ?? []) {
      this.block[this.at++] = sample;
      if (this.at === this.block.length) {
        this.port.postMessage(this.block);
        this.at = 0;
      }
    }
    return true;
  }
}
registerProcessor('jarvis-capture', Capture);
