"use client";

import { useEffect, useRef, useState } from "react";

/** Plays recorded footage from `at` on. Tells the real time of the picture as it plays. */
export function FootagePlayer({ camera, at, until, onTime }: {
  camera: { id: string; name: string };
  at: number;
  until: number;
  onTime: (ms: number) => void;
}) {
  const ref = useRef<HTMLVideoElement>(null);
  const [problem, setProblem] = useState("");
  const tell = useRef(onTime);
  tell.current = onTime;

  useEffect(() => {
    const video = ref.current!;
    let stop = () => {};
    let gone = false;
    setProblem("");
    void (async () => {
      const { default: Hls } = await import("hls.js");
      if (gone) return;
      if (!Hls.isSupported()) return setProblem("This browser cannot play recordings.");
      const query = new URLSearchParams({ start: new Date(at).toISOString(), end: new Date(until).toISOString() });
      const player = new Hls({ maxBufferLength: 60, backBufferLength: 60 });
      const timer = setInterval(() => { if (player.playingDate) tell.current(player.playingDate.getTime()); }, 500);
      stop = () => { clearInterval(timer); player.destroy(); };
      player.on(Hls.Events.LEVEL_LOADED, (_, { details }) => {
        // The first file usually starts before the moment that was asked for.
        const first = details.fragments[0]?.programDateTime;
        if (first && at > first) video.currentTime = (at - first) / 1000;
      });
      player.on(Hls.Events.ERROR, (_, data) => {
        if (!data.fatal) return;
        setProblem(
          data.response?.code === 404 ? "There is no footage here."
            : data.response?.code === 409 ? "The site is not connected now, and its recordings are kept there."
            : data.response?.code === 503 ? "The footage is still on its way from the site. Try again in a moment."
            : data.type === Hls.ErrorTypes.MEDIA_ERROR ? "This browser cannot play the footage. If the camera sends H.265, set it to H.264."
              : "The footage could not be loaded.",
        );
      });
      player.loadSource(`/api/v1/cameras/${camera.id}/footage/index.m3u8?${query}`);
      player.attachMedia(video);
    })();
    return () => { gone = true; stop(); };
  }, [camera.id, at, until]);

  return (
    <div className="player">
      <video ref={ref} controls muted autoPlay playsInline aria-label={`Recording from ${camera.name}`} hidden={!!problem} />
      {problem && <p className="player-note">{problem}</p>}
    </div>
  );
}
