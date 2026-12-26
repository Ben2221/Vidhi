import Link from "next/link";
import Empty from "@/components/Empty";

export default function NotFound() {
  return (
    <div className="panel">
      <Empty title="There is no page at this address">
        <p>It may have been deleted, or the link may be incomplete.</p>
        <p><Link href="/matters">Go to your matters</Link></p>
      </Empty>
    </div>
  );
}
