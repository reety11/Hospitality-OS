"use client";

type PubsPremisesDetailErrorProps = {
  error: Error;
  reset: () => void;
};

export default function PubsPremisesDetailError({
  error,
  reset,
}: PubsPremisesDetailErrorProps) {
  return (
    <div>
      <h1>Pub Detail</h1>
      <p className="muted">Unable to load premise detail right now.</p>
      <p className="muted">{error.message}</p>
      <button type="button" onClick={reset}>
        Retry
      </button>
    </div>
  );
}
