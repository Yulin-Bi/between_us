/**
 * 知间专属手绘情感印记图标（仅用于 5 个核心情感场域，其余工具控件保持精准现代线性图标）。
 */
export type ArtIconName =
  | "mango-me"
  | "emotion-sea"
  | "heart-mail"
  | "co-decide"
  | "promise-seal";

export function ArtIcon({
  name,
  size = 24,
  active = false,
}: {
  name: ArtIconName;
  size?: number;
  active?: boolean;
}) {
  const fillOpacity = active ? 0.24 : 0.14;
  switch (name) {
    case "mango-me":
      return (
        <svg
          width={size}
          height={size}
          viewBox="0 0 28 28"
          fill="none"
          aria-hidden="true"
        >
          <path
            d="M7.5 12c0-2.8.7-5.6 1.8-6 1-.3 2.3 1.7 3.1 2.9 1.6-.4 3.2-.4 4.6 0 1.2-1.4 3.2-1.2 4.3.7 1 1.7 1.3 3.7.4 4.8.2 2.6-.9 5.5-3.6 6.4-2.7.9-6.2.9-8.8 0-2.6-.9-3.2-3.8-2.6-6.5.2-1 .5-1.7.8-2.3Z"
            fill="currentColor"
            fillOpacity={fillOpacity}
            stroke="currentColor"
            strokeWidth="1.85"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <path
            d="M17 8.9c1.3-1.4 3.4-1 4.6 1.1 1 1.8 1.2 3.8.1 4.6-1 .7-2.2-.2-2.7-1.9"
            stroke="currentColor"
            strokeWidth="1.85"
            strokeLinecap="round"
          />
          <circle cx="11.4" cy="14.2" r="1.15" fill="currentColor" />
          <circle cx="16.3" cy="13.8" r="1.15" fill="currentColor" />
          <ellipse
            cx="13.8"
            cy="16.4"
            rx="2.1"
            ry="1.3"
            transform="rotate(-18 13.8 16.4)"
            fill="currentColor"
          />
          <path
            d="M17.8 20.2c1.6-.6 3.2.2 3.1 1.6-.9.4-2.2 0-3.1-.7Z"
            fill="#8fb084"
            stroke="currentColor"
            strokeWidth="1.35"
            strokeLinejoin="round"
          />
        </svg>
      );
    case "emotion-sea":
      return (
        <svg
          width={size}
          height={size}
          viewBox="0 0 28 28"
          fill="none"
          aria-hidden="true"
        >
          <path
            d="M19.8 6.2a4.6 4.6 0 1 1-5.6 5.6 3.8 3.8 0 0 0 5.6-5.6Z"
            fill="#e5a68e"
            fillOpacity="0.6"
            stroke="currentColor"
            strokeWidth="1.7"
            strokeLinejoin="round"
          />
          <path
            d="M4.5 16.5c2.8-2.4 5.4 2.2 8.6 0 3.1-2.1 5.6 2.1 10.4-.2"
            stroke="currentColor"
            strokeWidth="1.95"
            strokeLinecap="round"
          />
          <path
            d="M5.5 21.3c2.8-2 5.4 1.8 8.4 0 2.9-1.7 5.2 1.6 8.8-.2"
            stroke="currentColor"
            strokeWidth="1.75"
            strokeLinecap="round"
            opacity="0.62"
          />
        </svg>
      );
    case "heart-mail":
      return (
        <svg
          width={size}
          height={size}
          viewBox="0 0 28 28"
          fill="none"
          aria-hidden="true"
        >
          <rect
            x="4"
            y="7"
            width="20"
            height="14.5"
            rx="4"
            fill="currentColor"
            fillOpacity={fillOpacity}
            stroke="currentColor"
            strokeWidth="1.85"
            strokeLinejoin="round"
          />
          <path
            d="M5.5 9.2c3.2 2.9 6.2 4.9 8.5 5.6 2.3-.7 5.3-2.7 8.5-5.6"
            stroke="currentColor"
            strokeWidth="1.75"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <path
            d="M14 17.6c-1.8-1.3-3-2.3-3-3.4a1.7 1.7 0 0 1 3-1 1.7 1.7 0 0 1 3 1c0 1.1-1.2 2.1-3 3.4Z"
            fill="#e5a68e"
            stroke="currentColor"
            strokeWidth="1.25"
            strokeLinejoin="round"
          />
        </svg>
      );
    case "co-decide":
      return (
        <svg
          width={size}
          height={size}
          viewBox="0 0 28 28"
          fill="none"
          aria-hidden="true"
        >
          <path
            d="M5 11.2C5 7.9 7.8 5.5 11.5 5.5S18 7.9 18 11.2c0 3.2-2.8 5.6-6.5 5.6-1 0-1.9-.2-2.7-.5L5.6 18l.9-2.8C5.5 14.1 5 12.7 5 11.2Z"
            fill="currentColor"
            fillOpacity={fillOpacity}
            stroke="currentColor"
            strokeWidth="1.85"
            strokeLinejoin="round"
          />
          <path
            d="M16.5 11.4c3.6.2 6.5 2.4 6.5 5.4 0 1.3-.5 2.5-1.3 3.4l.8 2.4-2.9-1.4c-.9.3-1.9.5-3 .5-3 0-5.4-1.5-6.1-3.7"
            fill="#e5a68e"
            fillOpacity="0.28"
            stroke="currentColor"
            strokeWidth="1.85"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      );
    case "promise-seal":
      return (
        <svg
          width={size}
          height={size}
          viewBox="0 0 28 28"
          fill="none"
          aria-hidden="true"
        >
          <circle
            cx="14"
            cy="14"
            r="8.5"
            fill="currentColor"
            fillOpacity={fillOpacity}
            stroke="currentColor"
            strokeWidth="1.85"
          />
          <path
            d="M10.2 14.4c1.2 1.4 2.1 2.4 2.8 2.8 1.5-2.3 3.2-4.6 5.4-6.4"
            stroke="currentColor"
            strokeWidth="2.05"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <path
            d="M18.8 6.4c1.8-.9 3.6.1 3.7 1.9-1.5.7-3 .2-3.7-.9Z"
            fill="#8fb084"
            stroke="currentColor"
            strokeWidth="1.35"
            strokeLinejoin="round"
          />
        </svg>
      );
  }
}
