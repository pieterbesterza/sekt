import { useEffect } from "react";

/** Set the browser tab title for a page ("Pricing · SEKT"). */
export function useTitle(title: string) {
  useEffect(() => {
    document.title = title ? `${title} · SEKT` : "SEKT · AI video editor: raw footage in, finished video out";
  }, [title]);
}
