import { Link } from "react-router-dom";

/** What an address shows that no page has. */
export default function NoPage() {
  return (
    <div className="h-full flex flex-col items-center justify-center gap-3 px-4 text-sm text-center">
      <p className="text-dim">There's no page at this address.</p>
      <Link to="/agents" replace className="text-accent underline">Go to Chats</Link>
    </div>
  );
}
