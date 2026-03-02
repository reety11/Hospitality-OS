"use client";

type PubsLeadsErrorProps = {
  error: Error;
  reset: () => void;
};

export default function PubsLeadsError({ error, reset }: PubsLeadsErrorProps) {
  return (
    <div>
      <h1>Pubs Leads</h1>
      <p className="muted">Unable to load pub leads right now.</p>
      <p className="muted">{error.message}</p>
      <button type="button" onClick={reset}>
        Retry
      </button>
    </div>
  );
}
