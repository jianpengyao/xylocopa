// As files, not inline: on e-ink index.css takes the color out of all pictures but .svg files.
import logoLight from "../assets/logo-light.svg?no-inline";
import logoDark from "../assets/logo-dark.svg?no-inline";
import { APP_NAME } from "../lib/brand";

/** The logo without a ground: deep green squares on light themes, cream ones on dark themes. */
export default function Logo({ className = "" }) {
  return (
    <>
      <img src={logoLight} alt={APP_NAME} className={`${className} object-contain select-none dark:hidden`} draggable={false} />
      <img src={logoDark} alt={APP_NAME} className={`${className} object-contain select-none hidden dark:block`} draggable={false} />
    </>
  );
}
