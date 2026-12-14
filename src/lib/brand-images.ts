type ImageSource = { src: string; srcSet: string };
declare const __AUTH_SCENES__: Record<
  "day" | "night",
  ImageSource & { sizes: string }
>;
declare const __BRAND_LOGOS__: Record<"light" | "dark", ImageSource>;

// Vite injects the same candidates and sizes into the preload in index.html.
export const authScenes = __AUTH_SCENES__;
export const brandLogos = __BRAND_LOGOS__;
