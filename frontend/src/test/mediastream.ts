/** MediaStream mínimo (o jsdom não tem): guarda as tracks recebidas. */
export class MediaStreamFalso {
  constructor(private readonly tracks: { kind: string }[] = []) {}
  getTracks() {
    return this.tracks;
  }
  getAudioTracks() {
    return this.tracks.filter((t) => t.kind === "audio");
  }
  getVideoTracks() {
    return this.tracks.filter((t) => t.kind === "video");
  }
}
