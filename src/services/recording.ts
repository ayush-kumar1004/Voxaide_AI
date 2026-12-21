// MediaRecorder produces WebM, Ogg or MP4 depending on the browser. Decode it
// before sending genuine 16 kHz mono PCM so the server sees one stable format.
export async function toWave(recording: Blob): Promise<Blob> {
  const rate = 16000;
  const decoder = new OfflineAudioContext(1, 1, rate);
  const buffer = await decoder.decodeAudioData(await recording.arrayBuffer());
  if (buffer.duration > 90) throw new Error("Keep recordings under 90 seconds.");
  const size = buffer.length * 2;
  const wav = new DataView(new ArrayBuffer(44 + size));
  const label = (offset: number, value: string) =>
    [...value].forEach((character, i) => wav.setUint8(offset + i, character.charCodeAt(0)));
  label(0, "RIFF");
  wav.setUint32(4, 36 + size, true);
  label(8, "WAVEfmt ");
  wav.setUint32(16, 16, true);
  wav.setUint16(20, 1, true);
  wav.setUint16(22, 1, true);
  wav.setUint32(24, rate, true);
  wav.setUint32(28, rate * 2, true);
  wav.setUint16(32, 2, true);
  wav.setUint16(34, 16, true);
  label(36, "data");
  wav.setUint32(40, size, true);
  const channels = Array.from({ length: buffer.numberOfChannels }, (_, i) => buffer.getChannelData(i));
  for (let i = 0; i < buffer.length; i++) {
    const sample = channels.reduce((sum, channel) => sum + channel[i], 0) / channels.length;
    wav.setInt16(44 + 2 * i, Math.max(-1, Math.min(1, sample)) * 32767, true);
  }
  return new Blob([wav.buffer], { type: "audio/wav" });
}
