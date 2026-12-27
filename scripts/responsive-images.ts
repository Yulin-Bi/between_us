import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { basename } from "node:path";
import sharp from "sharp";
import type { Plugin } from "vite";
import { avatarCatalog } from "../src/features/auth/avatar-catalog";

// Keep public/ untouched for old clients. The publisher already retains flat
// /assets/<name>-<8 chars>.<ext> paths across releases, including rollbacks.
export async function responsiveImages(): Promise<Plugin> {
  const files = new Map<string, Buffer>();
  function asset(name: string, bytes: Buffer, ext = "webp") {
    const hash = createHash("sha256")
      .update(bytes)
      .digest("base64url")
      .slice(0, 8);
    const url = `/assets/${name}-${hash}.${ext}`;
    files.set(url, bytes);
    return url;
  }

  async function variants(
    path: string,
    widths: number[],
    quality: number,
    previewsOnly = false,
  ) {
    const original = await readFile("public" + path);
    const name = basename(path, ".webp");
    const { width } = await sharp(original).metadata();
    const src = asset(name, original);
    const thumbs = await Promise.all(
      widths.map(async (w) => {
        if (w >= width) throw Error(`Invalid thumbnail width ${w} for ${path}`);
        const bytes = await sharp(original)
          .resize(w)
          .webp({ quality })
          .toBuffer();
        return `${asset(`${name}-${w}`, bytes)} ${w}w`;
      }),
    );
    if (!previewsOnly) thumbs.push(`${src} ${width}w`);
    return { src, srcSet: thumbs.join(", ") };
  }

  const scene = async (theme: string) => ({
    ...(await variants(
      `/assets/dogcat/scenes/auth-scene-${theme}.webp`,
      [480, 840, 960],
      83,
    )),
    // object-fit: cover. Desktop's 540px-tall panel needs >=810 source pixels.
    sizes:
      "(min-width: 960px) 840px, (min-width: 701px) 375px, (min-width: 460px) 460px, 100vw",
  });
  const logo = (theme: string) =>
    variants(
      `/assets/brand/logo/logo-horizontal-${theme}.webp`,
      [96, 144, 224],
      90,
    );
  const favicon = async (color: string) => {
    const bytes = await sharp(
      `public/assets/brand/logo/favicon-${color}-192.png`,
    )
      .resize(48)
      .png({ palette: true })
      .toBuffer();
    return asset(`favicon-${color}-48`, bytes, "png");
  };
  const [day, night, light, dark, green, cream, avatars] = await Promise.all([
    scene("day"),
    scene("night"),
    logo("light"),
    logo("dark"),
    favicon("green"),
    favicon("cream"),
    Promise.all(
      avatarCatalog.map(async (path) => [
        path,
        await variants(path, [48, 96, 192], 86, true),
      ]),
    ),
  ]);
  const scenes = JSON.stringify({ day, night });

  return {
    name: "responsive-images",
    config() {
      return {
        define: {
          __AUTH_SCENES__: scenes,
          __BRAND_LOGOS__: JSON.stringify({ light, dark }),
          __AVATAR_IMAGES__: JSON.stringify(Object.fromEntries(avatars)),
        },
      };
    },
    transformIndexHtml(html) {
      return html
        .replace("__AUTH_SCENES__", scenes)
        .replace("__FAVICON_GREEN__", green)
        .replace("__FAVICON_CREAM__", cream);
    },
    generateBundle() {
      for (const [url, source] of files)
        this.emitFile({
          type: "asset",
          name: basename(url),
          fileName: url.slice(1),
          source,
        });
    },
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const url = req.url?.split("?")[0] ?? "";
        const bytes = files.get(url);
        if (!bytes) return next();
        res.setHeader(
          "Content-Type",
          url.endsWith(".png") ? "image/png" : "image/webp",
        );
        res.end(bytes);
      });
    },
  };
}
