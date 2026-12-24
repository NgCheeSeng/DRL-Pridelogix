export type AppRoute = "/" | "/clients" | "/settings" | "/booking";

export type Navigate = (route: AppRoute) => void;

export function resolveRoute(pathname: string): AppRoute {
  if (pathname.startsWith("/booking")) return "/booking";
  if (pathname.startsWith("/clients")) return "/clients";
  if (pathname.startsWith("/settings")) return "/settings";
  return "/";
}

/** Plain left-click on an in-app link → client-side navigation; modified clicks keep browser defaults. */
export function handleInAppLink(
  e: React.MouseEvent<HTMLAnchorElement>,
  target: AppRoute,
  navigate: Navigate
): void {
  if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
  e.preventDefault();
  navigate(target);
}
