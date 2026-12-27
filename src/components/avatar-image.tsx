declare const __AVATAR_IMAGES__: Record<
  string,
  { src: string; srcSet: string }
>;
const avatars = __AVATAR_IMAGES__;

export function fullAvatar(src: string) {
  return avatars[src]?.src ?? src;
}

// Only the lightbox requests the full-size image on responsive browsers.
export function AvatarImage({
  src,
  size,
  alt = "",
}: {
  src: string;
  size: number;
  alt?: string;
}) {
  return (
    <img
      sizes={`${size}px`}
      srcSet={avatars[src]?.srcSet}
      src={fullAvatar(src)}
      width={size}
      height={size}
      alt={alt}
    />
  );
}
