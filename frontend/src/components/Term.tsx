/** A jargon word with its plain-language meaning on hover, linking to its glossary entry. */
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { TERMS } from "../lib/glossary";

export function Term({ id, children }: { id: string; children?: ReactNode }) {
  const e = TERMS[id];
  if (!e) return <>{children}</>;
  return (
    <Link
      to={`/glossary#${id}`}
      title={`${e.term}: ${e.short} (click for more)`}
      className="cursor-help text-inherit underline decoration-dotted decoration-1 underline-offset-2 hover:text-accent hover:no-underline"
      onClick={(ev) => ev.stopPropagation()}
    >
      {children ?? e.term}
    </Link>
  );
}
