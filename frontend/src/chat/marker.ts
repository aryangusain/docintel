/** Classes for a citation marker "[n]": evidence yellow, inverted when its source is open. */
export const citationMarker = (active: boolean) =>
  `data whitespace-nowrap rounded-sm px-0.5 ${active ? 'bg-evidence text-bg' : 'text-evidence'}`
