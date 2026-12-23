// The app's name and what follows from it. brand.json in the root is the one place of the name;
// the server, the scripts and vite.config.js take it from there, too.
import brand from "../../../brand.json";

export const APP_NAME = brand.name;
export const APP_SLUG = brand.slug;
export const APP_SHORT = brand.short;
export const APP_ENV = brand.env[0];
export const APP_REPO = brand.repo;
export const APP_PORTS = brand.ports;

/** The present name first, then the previous ones, newest first. Old chats and browsers still hold them. */
export const NAMES = [brand, ...brand.previous].map(({ slug, short }) => ({ slug, short }));

/** Name of a browser key or an event of this app: "device-id" -> "<short>:device-id". */
export const named = (name) => `${APP_SHORT}:${name}`;

/** Fills in the name where nothing can be imported: index.html and the service-worker files in public/. */
export const fillBrand = (text) => text
  .replaceAll("__APP_NAMES__", JSON.stringify(NAMES))
  .replaceAll("__APP_NAME__", APP_NAME)
  .replaceAll("__APP_SLUG__", APP_SLUG)
  .replaceAll("__APP_SHORT__", APP_SHORT)
  .replaceAll("__APP_REPO__", APP_REPO);
