// Small line icons, drawn in the page so that nothing has to be downloaded.
"use strict";

const ICONS = {
  unlock: "M6 11h12v9H6z M9 11V7a3 3 0 0 1 5.8-1.1",
  knock: "M14 4l6 6-3 3-6-6z M12.5 10.5L4 19l1.5 1.5L14 12 M3 8l3 1 M7 3l1 3",
  bulb: "M9 18h6 M10 21h4 M12 3a6 6 0 0 0-3.5 10.9c.6.5.9 1.2.9 2.1h5.2c0-.9.3-1.6.9-2.1A6 6 0 0 0 12 3z",
  off: "M5 5l14 14 M19 5L5 19",
  flame: "M12 3c1 4 6 5.500 6 10.500a6 6 0 0 1-12 0c0-2.500 1.500-4 2.500-5 0 2 1 3 2 3 1.500-2.500 0-5.500 1.500-8.500z",
  power: "M12 3v9 M7 6.500a8 8 0 1 0 10 0",
  relay: "M3 12h5 M16 12h5 M8 12l8-5 M8 12m-1 0a1 1 0 1 0 2 0a1 1 0 1 0-2 0",
  refresh: "M20 11a8 8 0 1 0-2.300 6 M20 5v6h-6",
  reset: "M4 11a8 8 0 1 1 2.300 6 M4 5v6h6",
  play: "M7 5l12 7-12 7z",
  stop: "M6 6h12v12H6z",
  show: "M2 12s3.500-6 10-6 10 6 10 6-3.500 6-10 6-10-6-10-6z M12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6",
  hide: "M3 3l18 18 M6 7c-2.500 2-4 5-4 5s3.500 6 10 6c1.500 0 2.800-.300 4-.800 M10 6.200c.600-.100 1.300-.200 2-.200 6.500 0 10 6 10 6s-.800 1.400-2.200 2.900",
  up: "M12 20V5 M6 11l6-6 6 6",
  down: "M12 4v15 M6 13l6 6 6-6",
  pulse: "M2 14h5V6h6v8h9",
  send: "M3 11l18-8-8 18-2-8z",
  shield: "M12 3l8 3v6c0 5-3.500 8-8 9-4.500-1-8-4-8-9V6z",
};

function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}
