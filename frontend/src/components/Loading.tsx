/** Bars in the shape of a heading and a few lines, while a page fetches its data. */
export default function Loading() {
  return (
    <div className="loading" role="status">
      <span className="sr-only">Loading…</span>
      <i /><i /><i /><i />
    </div>
  );
}
