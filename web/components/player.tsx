"use client";

import { type ReactNode, useEffect, useRef, useState } from "react";
import { api, ApiError, type Camera, type Playback } from "@/lib/api";
import { STATE_LABEL } from "@/lib/format";

// HLS has to collect a few seconds of video before it can begin.
const PATIENCE_MS = { webrtc: 8000, hls: 20000 };

/** Connect over WebRTC. Resolves at the first picture; `ended` settles when it stops. */
async function webrtc(video: HTMLVideoElement, playback: Playback, signal: AbortSignal) {
  const peer = new RTCPeerConnection();
  signal.addEventListener("abort", () => peer.close());
  peer.addTransceiver("video", { direction: "recvonly" });
  const ended = new Promise<void>((resolve) => {
    peer.onconnectionstatechange = () => {
      if (["failed", "disconnected", "closed"].includes(peer.connectionState)) resolve();
    };
  });
  peer.ontrack = (e) => { video.srcObject = e.streams[0] ?? new MediaStream([e.track]); };
  await peer.setLocalDescription(await peer.createOffer());
  await new Promise<void>((resolve) => {
    if (peer.iceGatheringState === "complete") return resolve();
    peer.onicegatheringstatechange = () => peer.iceGatheringState === "complete" && resolve();
    setTimeout(resolve, 1500);
  });
  const response = await fetch(playback.webrtc_url, {
    method: "POST",
    headers: { "Content-Type": "application/sdp", Authorization: `Bearer ${playback.token}` },
    body: peer.localDescription!.sdp,
    signal,
  });
  if (!response.ok) throw new Error(`WebRTC: HTTP ${response.status}`);
  await peer.setRemoteDescription({ type: "answer", sdp: await response.text() });
  await firstFrame(video, ended, PATIENCE_MS.webrtc);
  return { ended }; // wrapped, because an async function would wait for a bare promise
}

/** The fallback where WebRTC is blocked or the browser cannot decode it. */
async function hls(video: HTMLVideoElement, playback: Playback, signal: AbortSignal) {
  const { default: Hls } = await import("hls.js");
  if (!Hls.isSupported()) throw new Error("This browser cannot play the stream");
  const player = new Hls({
    // The token opens the session; the addresses in the reply then carry the session itself.
    xhrSetup: (xhr, url) => {
      if (url === playback.hls_url) xhr.setRequestHeader("Authorization", `Bearer ${playback.token}`);
    },
    liveSyncDurationCount: 2,
  });
  signal.addEventListener("abort", () => player.destroy());
  const ended = new Promise<void>((resolve) => {
    player.on(Hls.Events.ERROR, (_, data) => { if (data.fatal) resolve(); });
  });
  video.srcObject = null;
  player.attachMedia(video);
  player.loadSource(playback.hls_url);
  // Without this, a video that begins with a small gap waits there: hls.js only skips gaps while playing.
  player.once(Hls.Events.MANIFEST_PARSED, () => void video.play().catch(() => undefined));
  await firstFrame(video, ended, PATIENCE_MS.hls);
  return { ended }; // wrapped, because an async function would wait for a bare promise
}

function firstFrame(video: HTMLVideoElement, ended: Promise<void>, patience: number) {
  return new Promise<void>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("No picture arrived")), patience);
    const done = () => { clearTimeout(timer); resolve(); };
    if ("requestVideoFrameCallback" in video) video.requestVideoFrameCallback(done);
    else (video as HTMLVideoElement).addEventListener("playing", done, { once: true });
    void ended.then(() => { clearTimeout(timer); reject(new Error("The connection closed")); });
  });
}

export function Player({ camera, children }: { camera: Camera; children?: ReactNode }) {
  const ref = useRef<HTMLVideoElement>(null);
  const [status, setStatus] = useState<{ live: boolean; text: string }>({ live: false, text: "Connecting" });
  const watchable = camera.state === "online";
  const { id } = camera;

  useEffect(() => {
    const video = ref.current;
    if (!watchable || !video) return;
    const stop = new AbortController();
    void (async () => {
      let direct = true; // false after WebRTC failed: it cannot carry the video of some cameras
      for (let attempt = 0; !stop.signal.aborted; attempt++) {
        const connection = new AbortController();
        const forward = () => connection.abort();
        stop.signal.addEventListener("abort", forward);
        setStatus({ live: false, text: attempt ? "Reconnecting" : "Connecting" });
        try {
          const start = () => api<Playback>(`/cameras/${id}/playback`, "POST");
          let method = "WebRTC";
          let connected: { ended: Promise<void> };
          const first = new AbortController();
          connection.signal.addEventListener("abort", () => first.abort());
          try {
            if (!direct) throw new Error("WebRTC did not work before");
            connected = await webrtc(video, await start(), first.signal);
          } catch (error) {
            first.abort();
            if (stop.signal.aborted || error instanceof ApiError) throw error;
            method = "HLS";
            direct = !direct; // if HLS fails as well, WebRTC gets another chance
            connected = await hls(video, await start(), connection.signal);
            direct = false;
          }
          setStatus({ live: true, text: method === "HLS" ? "Live, a few seconds behind" : "Live" });
          attempt = 0;
          await connected.ended;
        } catch (error) {
          if (error instanceof ApiError && error.status !== 0) {
            setStatus({ live: false, text: error.message });
            if (error.status !== 429 && error.status < 500) return;
          }
        }
        connection.abort();
        stop.signal.removeEventListener("abort", forward);
        await new Promise((r) => setTimeout(r, Math.min(15000, 1000 * 2 ** attempt)));
      }
    })();
    return () => { stop.abort(); video.srcObject = null; };
  }, [id, watchable]);

  const text = watchable ? status.text : (camera.state_detail ?? STATE_LABEL[camera.state]);
  const live = watchable && status.live;
  return (
    <div className="player">
      <video ref={ref} muted autoPlay playsInline aria-label={`Live video from ${camera.name}`} hidden={!watchable} />
      {!live && <p className="player-note">{text}</p>}
      {live && children}
      {live && <span className="live">{text}</span>}
    </div>
  );
}
