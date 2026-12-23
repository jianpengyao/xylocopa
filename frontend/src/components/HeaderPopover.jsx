import { useLayoutEffect, useRef, useState } from "react";
import PopoverArrow from "./PopoverArrow";

const EDGE = 8; // px that stay free between the card and the left edge of the screen

/** Card below a button in the page header, right-aligned with it. If it would
 *  begin left of the screen, as it does on a phone, it moves to the right and its
 *  arrow stays at the button. */
export default function HeaderPopover({ children }) {
  const ref = useRef(null);
  const [shift, setShift] = useState(0);
  useLayoutEffect(() => { // after every render: the content can load later and be wider
    const unshifted = ref.current.getBoundingClientRect().left - shift;
    setShift(Math.max(0, Math.ceil(EDGE - unshifted)));
  }); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div ref={ref} className="absolute top-full mt-2 z-50" style={{ minWidth: 260, right: -shift }}>
      <PopoverArrow size={12} align="right" offset={12 + shift} />
      <div className="bg-surface border border-edge rounded-xl shadow-lg overflow-hidden" style={{ boxShadow: "0 8px 30px var(--color-shadow)" }}>
        {children}
      </div>
    </div>
  );
}
