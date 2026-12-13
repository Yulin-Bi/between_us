/**
 * 蜡笔 / 油画棒绘本质感特效模块：
 * - CrayonSvgDefs：全局共享的轻量 SVG 滤镜，将线条、雪堆与海浪边缘柔化为粉糯蜡笔笔触。
 * - CrayonSnowScene：「生活日历」按钮内的蜡笔飘雪 + 底部积雪（夜间带柔白月光晕）。
 * - CrayonSeaScene：「情绪海」按钮内的蜡笔层叠流动海浪 + 浪尖浮光（夜间带月光海面泛光）。
 */

export function CrayonSvgDefs() {
  return (
    <svg
      className="d1-crayon-defs"
      width="0"
      height="0"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        {/* 细笔蜡笔 / 粉彩边缘（适合信纸分隔线、小装饰，留足纵向余量避免裁切） */}
        <filter
          id="d1-crayon-stroke"
          x="-12%"
          y="-220%"
          width="124%"
          height="540%"
          colorInterpolationFilters="sRGB"
        >
          <feTurbulence
            type="fractalNoise"
            baseFrequency="0.62"
            numOctaves="3"
            seed="11"
            result="noise"
          />
          <feDisplacementMap
            in="SourceGraphic"
            in2="noise"
            scale="2.6"
            xChannelSelector="R"
            yChannelSelector="G"
          />
        </filter>

        {/* 信纸外圈蜡笔粉边（紧凑缓冲框，性能轻盈且四角自然不拉伸） */}
        <filter
          id="d1-crayon-border-fx"
          x="-4%"
          y="-4%"
          width="108%"
          height="108%"
          colorInterpolationFilters="sRGB"
        >
          <feTurbulence
            type="fractalNoise"
            baseFrequency="0.54"
            numOctaves="3"
            seed="7"
            result="noise"
          />
          <feDisplacementMap
            in="SourceGraphic"
            in2="noise"
            scale="3.2"
            xChannelSelector="R"
            yChannelSelector="G"
          />
        </filter>

        {/* 厚涂油画棒轮廓（适合积雪山坡、翻涌海浪） */}
        <filter
          id="d1-crayon-rough"
          x="-6%"
          y="-45%"
          width="112%"
          height="190%"
          colorInterpolationFilters="sRGB"
        >
          <feTurbulence
            type="fractalNoise"
            baseFrequency="0.34"
            numOctaves="3"
            seed="5"
            result="noise"
          />
          <feDisplacementMap
            in="SourceGraphic"
            in2="noise"
            scale="4.4"
            xChannelSelector="R"
            yChannelSelector="G"
          />
        </filter>

        {/* 绘本小图形蜡笔绒边（适合太阳、月亮、云朵、星星） */}
        <filter
          id="d1-crayon-shape"
          x="-20%"
          y="-20%"
          width="140%"
          height="140%"
          colorInterpolationFilters="sRGB"
        >
          <feTurbulence
            type="fractalNoise"
            baseFrequency="0.48"
            numOctaves="3"
            seed="9"
            result="noise"
          />
          <feDisplacementMap
            in="SourceGraphic"
            in2="noise"
            scale="2.8"
            xChannelSelector="R"
            yChannelSelector="G"
          />
        </filter>

        {/* 绘本角色柔墨边（细微手绘笔触，保持五官与轮廓清晰不糊） */}
        <filter
          id="d1-crayon-ink"
          x="-12%"
          y="-12%"
          width="124%"
          height="124%"
          colorInterpolationFilters="sRGB"
        >
          <feTurbulence
            type="fractalNoise"
            baseFrequency="0.42"
            numOctaves="2"
            seed="13"
            result="noise"
          />
          <feDisplacementMap
            in="SourceGraphic"
            in2="noise"
            scale="1.05"
            xChannelSelector="R"
            yChannelSelector="G"
          />
        </filter>
      </defs>
    </svg>
  );
}

const SNOWFLAKES = [
  { left: 8, size: 5.5, dur: 8.6, delay: -2.1, drift: 7, soft: true },
  { left: 16, size: 4, dur: 9.8, delay: -6.4, drift: -6, soft: true },
  { left: 25, size: 6.5, dur: 7.4, delay: -1.2, drift: 9, soft: false },
  { left: 33, size: 4.5, dur: 10.2, delay: -5.3, drift: -8, soft: true },
  { left: 42, size: 7, dur: 7.9, delay: -3.7, drift: 8, soft: false },
  { left: 50, size: 4, dur: 9.4, delay: -7.8, drift: -5, soft: true },
  { left: 57, size: 6, dur: 6.8, delay: -0.9, drift: 10, soft: false },
  { left: 64, size: 8, dur: 7.2, delay: -4.4, drift: -7, soft: false },
  { left: 71, size: 5, dur: 8.8, delay: -2.6, drift: 6, soft: true },
  { left: 77, size: 7.5, dur: 6.5, delay: -5.9, drift: -9, soft: false },
  { left: 83, size: 4.5, dur: 9.1, delay: -1.8, drift: 7, soft: true },
  { left: 89, size: 6.5, dur: 7.6, delay: -3.2, drift: -6, soft: false },
  { left: 94, size: 5.5, dur: 8.3, delay: -6.9, drift: -5, soft: true },
  { left: 60, size: 4.2, dur: 10.6, delay: -8.1, drift: 5, soft: true },
  { left: 80, size: 5.8, dur: 6.9, delay: -4.1, drift: 8, soft: false },
  { left: 46, size: 5.2, dur: 8.4, delay: -0.4, drift: -7, soft: false },
] as const;

export function CrayonSnowScene() {
  return (
    <span className="d1-snow-scene" aria-hidden="true">
      <span className="d1-snow-flakes">
        {SNOWFLAKES.map((f, idx) => (
          <i
            key={idx}
            className={`d1-snow-flake${f.soft ? " is-soft" : ""}`}
            style={{
              left: `${f.left}%`,
              width: `${f.size}px`,
              height: `${f.size}px`,
              animationDuration: `${f.dur}s`,
              animationDelay: `${f.delay}s`,
              ["--d1-drift" as string]: `${f.drift}px`,
            }}
          />
        ))}
      </span>

      <svg
        className="d1-snow-drifts"
        viewBox="0 0 360 54"
        preserveAspectRatio="none"
      >
        <g filter="url(#d1-crayon-rough)">
          {/* 后层淡紫蓝雪坡阴影（呼应绘本雪地冷柔紫蓝影） */}
          <path
            className="d1-snow-drift-back"
            d="M-12,56 L-12,35 C38,29 74,40 128,34 C188,28 228,16 286,18 C320,19 344,12 372,16 L372,56 Z"
          />
          {/* 前层蓬松粉白积雪 */}
          <path
            className="d1-snow-drift-front"
            d="M-12,56 L-12,42 C34,37 82,45 144,39 C202,33 246,24 302,24 C332,24 352,20 372,22 L372,56 Z"
          />
          {/* 积雪脊线高光（夜间泛起柔和白光晕） */}
          <path
            className="d1-snow-crest"
            d="M-6,42 C36,37 84,45 144,39 C202,33 246,24 302,24 C332,24 350,20 368,22"
            fill="none"
            strokeWidth="2.8"
            strokeLinecap="round"
          />
        </g>
      </svg>
    </span>
  );
}

const SEA_SPARKLES = [
  { left: 54, bottom: 30, size: 4.5, dur: 4.2, delay: -0.6 },
  { left: 66, bottom: 36, size: 5.5, dur: 5.1, delay: -2.2 },
  { left: 75, bottom: 26, size: 4, dur: 4.6, delay: -1.4 },
  { left: 83, bottom: 34, size: 6, dur: 5.6, delay: -3.1 },
  { left: 91, bottom: 28, size: 4.2, dur: 4.8, delay: -0.9 },
  { left: 44, bottom: 24, size: 3.8, dur: 5.4, delay: -2.8 },
] as const;

export function CrayonSeaScene() {
  return (
    <span className="d1-sea-scene" aria-hidden="true">
      {/* 浪尖微光与蜡笔小水珠 */}
      <span className="d1-sea-sparkles">
        {SEA_SPARKLES.map((s, idx) => (
          <i
            key={idx}
            className="d1-sea-sparkle"
            style={{
              left: `${s.left}%`,
              bottom: `${s.bottom}px`,
              width: `${s.size}px`,
              height: `${s.size}px`,
              animationDuration: `${s.dur}s`,
              animationDelay: `${s.delay}s`,
            }}
          />
        ))}
      </span>

      {/* 三层无缝循环的油画棒柔彩海浪 */}
      <span className="d1-sea-layer is-back">
        <svg viewBox="0 0 800 58" preserveAspectRatio="none">
          <g filter="url(#d1-crayon-rough)">
            <path
              className="d1-sea-wave-back"
              d="M0,26 Q50,15 100,25 T200,24 T300,26 T400,26 Q450,15 500,25 T600,24 T700,26 T800,26 L800,60 L0,60 Z"
            />
          </g>
        </svg>
      </span>

      <span className="d1-sea-layer is-mid">
        <svg viewBox="0 0 800 58" preserveAspectRatio="none">
          <g filter="url(#d1-crayon-rough)">
            <path
              className="d1-sea-wave-mid"
              d="M0,33 Q55,22 110,32 T220,33 T320,31 T400,33 Q455,22 510,32 T620,33 T720,31 T800,33 L800,60 L0,60 Z"
            />
          </g>
        </svg>
      </span>

      <span className="d1-sea-layer is-front">
        <svg viewBox="0 0 800 58" preserveAspectRatio="none">
          <g filter="url(#d1-crayon-rough)">
            <path
              className="d1-sea-wave-front"
              d="M0,40 Q48,30 100,39 T200,40 T300,38 T400,40 Q448,30 500,39 T600,40 T700,38 T800,40 L800,60 L0,60 Z"
            />
            <path
              className="d1-sea-foam"
              d="M0,40 Q48,30 100,39 T200,40 T300,38 T400,40 Q448,30 500,39 T600,40 T700,38 T800,40"
              fill="none"
              strokeWidth="3"
              strokeLinecap="round"
            />
          </g>
        </svg>
      </span>
    </span>
  );
}

const SKY_FLAKES_LEFT = [
  { left: 18, size: 4.5, dur: 8.8, delay: -1.4, drift: 6, soft: true },
  { left: 46, size: 5.5, dur: 7.4, delay: -4.2, drift: -5, soft: false },
  { left: 66, size: 4, dur: 9.6, delay: -2.9, drift: 5, soft: true },
  { left: 84, size: 6, dur: 7.8, delay: -5.6, drift: -6, soft: false },
  { left: 32, size: 3.8, dur: 10.1, delay: -7.1, drift: 4, soft: true },
] as const;

const SKY_FLAKES_RIGHT = [
  { left: 14, size: 4.2, dur: 9.2, delay: -2.3, drift: -5, soft: true },
  { left: 38, size: 5.8, dur: 7.6, delay: -5.1, drift: 6, soft: false },
  { left: 62, size: 4.5, dur: 8.9, delay: -0.8, drift: -6, soft: true },
  { left: 78, size: 5.2, dur: 7.2, delay: -3.7, drift: 5, soft: false },
  { left: 90, size: 3.8, dur: 9.8, delay: -6.4, drift: -4, soft: true },
] as const;

const SKY_SEA_SHIMMER_LEFT = [
  { left: 26, bottom: 14, size: 3.8, dur: 4.6, delay: -1.1 },
  { left: 54, bottom: 22, size: 4.6, dur: 5.2, delay: -2.8 },
  { left: 76, bottom: 12, size: 4.2, dur: 4.4, delay: -0.5 },
  { left: 88, bottom: 48, size: 3.5, dur: 5.6, delay: -3.4 },
] as const;

const SKY_SEA_SHIMMER_RIGHT = [
  { left: 20, bottom: 16, size: 4, dur: 4.9, delay: -0.9 },
  { left: 48, bottom: 14, size: 4.5, dur: 4.3, delay: -2.4 },
  { left: 72, bottom: 20, size: 3.8, dur: 5.4, delay: -1.7 },
  { left: 88, bottom: 46, size: 3.6, dur: 4.7, delay: -3.2 },
] as const;

/**
 * 蜡笔小太阳（日间）↔ 蜡笔弯月亮（夜间）：
 * 用于「传达心意」与「最近生活」，柔毛蜡笔轮廓 + 轻缓呼吸光晕。
 * ambient="snow" 叠加同源细雪飘落；ambient="sea" 叠加情绪海同源微光浮粒。
 */
export function CrayonSunMoonScene({
  variant = "warm",
  ambient,
}: {
  variant?: "warm" | "fresh";
  ambient?: "snow" | "sea";
}) {
  return (
    <span
      className={`d1-sky-scene is-sunmoon is-${variant}`}
      aria-hidden="true"
    >
      {ambient === "snow" && (
        <span className="d1-snow-flakes is-subtle">
          {SKY_FLAKES_LEFT.map((f, idx) => (
            <i
              key={idx}
              className={`d1-snow-flake${f.soft ? " is-soft" : ""}`}
              style={{
                left: `${f.left}%`,
                width: `${f.size}px`,
                height: `${f.size}px`,
                animationDuration: `${f.dur}s`,
                animationDelay: `${f.delay}s`,
                ["--d1-drift" as string]: `${f.drift}px`,
              }}
            />
          ))}
        </span>
      )}
      {ambient === "sea" && (
        <span className="d1-sea-sparkles is-sky">
          {SKY_SEA_SHIMMER_LEFT.map((s, idx) => (
            <i
              key={idx}
              className="d1-sea-sparkle"
              style={{
                left: `${s.left}%`,
                bottom: `${s.bottom}px`,
                width: `${s.size}px`,
                height: `${s.size}px`,
                animationDuration: `${s.dur}s`,
                animationDelay: `${s.delay}s`,
              }}
            />
          ))}
        </span>
      )}
      {/* 日间：左上暖融融蜡笔小太阳 + 右侧轻漂伴云，与右卡连成整片晴空（分离静态滤镜与旋转层，避免逐帧滤镜重算） */}
      <span className="d1-sky-day">
        <svg className="d1-sun-svg" viewBox="0 0 92 92">
          <g className="d1-sun-rays">
            <line x1="46" y1="11" x2="46" y2="19" />
            <line x1="46" y1="73" x2="46" y2="81" />
            <line x1="11" y1="46" x2="19" y2="46" />
            <line x1="73" y1="46" x2="81" y2="46" />
            <line x1="21" y1="21" x2="27" y2="27" />
            <line x1="65" y1="65" x2="71" y2="71" />
            <line x1="71" y1="21" x2="65" y2="27" />
            <line x1="27" y1="65" x2="21" y2="71" />
          </g>
          <g filter="url(#d1-crayon-shape)">
            <circle className="d1-sun-halo" cx="46" cy="46" r="21" />
            <circle className="d1-sun-core" cx="46" cy="46" r="16.5" />
            <circle className="d1-sun-cheek" cx="41" cy="41" r="5.5" />
          </g>
        </svg>

        <svg
          className="d1-sky-companion-svg"
          viewBox="0 0 180 126"
          preserveAspectRatio="xMidYMin meet"
        >
          {/* 右上舒展软云 */}
          <g className="d1-cloud-front">
            <ellipse
              className="d1-cloud-shadow"
              cx="126"
              cy="30"
              rx="22"
              ry="4"
            />
            <path
              className="d1-cloud-fill"
              d="M104,29 C98,29 95,25 96,20 C97,16 101,13 106,14 C108,8 115,5 122,7 C127,8 130,12 131,15 C135,13 140,14 143,17 C146,20 147,24 145,27 C143,29 139,29 135,29 L104,29 Z"
            />
          </g>
          {/* 右侧低飘游云（落在右侧留白区，衔接右卡天空） */}
          <g className="d1-cloud-back">
            <path d="M134,64 C129,64 126,61 127,57 C128,54 131,52 135,53 C137,49 143,48 148,50 C152,52 154,55 154,58 C157,59 159,61 158,63 C157,64 154,65 150,65 L134,64 Z" />
          </g>
        </svg>
      </span>

      {/* 夜间：左上蜡笔弯月亮 + 分散微闪的伴星群，与右卡连成整片星空 */}
      <span className="d1-sky-night">
        <svg className="d1-moon-svg" viewBox="0 0 92 92">
          <g className="d1-moon-body">
            <path
              className="d1-moon-crescent"
              d="M52.5,19.5 C37.2,21.4 26.8,35.6 29.2,51.0 C31.6,66.4 46.2,76.4 61.4,73.2 C65.8,72.3 69.8,70.2 73.0,67.2 C63.2,67.6 54.0,61.2 51.6,51.2 C49.1,40.8 54.4,30.2 63.4,25.2 C60.0,21.4 56.4,19.0 52.5,19.5 Z"
            />
          </g>
          <circle className="d1-moon-star is-b" cx="69" cy="40" r="2.2" />
        </svg>

        <svg
          className="d1-sky-companion-stars"
          viewBox="0 0 180 126"
          preserveAspectRatio="xMidYMin meet"
        >
          {/* 右上温润四角星 */}
          <path
            className="d1-star-shape is-sub"
            d="M128,13 Q129.6,20.5 137,22 Q129.6,23.5 128,31 Q126.4,23.5 119,22 Q126.4,20.5 128,13 Z"
          />
          {/* 右中留白处轻闪小星（错落层次） */}
          <path
            className="d1-star-shape is-tiny"
            d="M150,50 Q151.1,54.8 156,56 Q151.1,57.2 150,62 Q148.9,57.2 144,56 Q148.9,54.8 150,50 Z"
          />
          {/* 疏朗散开的星点 */}
          <circle className="d1-star-dot is-d2" cx="82" cy="14" r="1.8" />
          <circle className="d1-star-dot is-d3" cx="162" cy="17" r="2.0" />
          <circle className="d1-star-dot is-d1" cx="98" cy="38" r="1.7" />
          <circle className="d1-star-dot is-d2 is-soft" cx="136" cy="86" r="1.8" />
        </svg>
      </span>
    </span>
  );
}

/**
 * 蜡笔软云朵（日间）↔ 蜡笔星光群（夜间）：
 * 用于「一起决定」与「情绪回顾」，云朵轻缓游弋、夜星柔光轻闪。
 * ambient="snow" 叠加同源细雪飘落；ambient="sea" 叠加情绪海同源微光浮粒。
 */
export function CrayonCloudStarScene({
  variant = "oat",
  ambient,
}: {
  variant?: "oat" | "rose";
  ambient?: "snow" | "sea";
}) {
  return (
    <span
      className={`d1-sky-scene is-cloudstar is-${variant}`}
      aria-hidden="true"
    >
      {ambient === "snow" && (
        <span className="d1-snow-flakes is-subtle">
          {SKY_FLAKES_RIGHT.map((f, idx) => (
            <i
              key={idx}
              className={`d1-snow-flake${f.soft ? " is-soft" : ""}`}
              style={{
                left: `${f.left}%`,
                width: `${f.size}px`,
                height: `${f.size}px`,
                animationDuration: `${f.dur}s`,
                animationDelay: `${f.delay}s`,
                ["--d1-drift" as string]: `${f.drift}px`,
              }}
            />
          ))}
        </span>
      )}
      {ambient === "sea" && (
        <span className="d1-sea-sparkles is-sky">
          {SKY_SEA_SHIMMER_RIGHT.map((s, idx) => (
            <i
              key={idx}
              className="d1-sea-sparkle"
              style={{
                left: `${s.left}%`,
                bottom: `${s.bottom}px`,
                width: `${s.size}px`,
                height: `${s.size}px`,
                animationDuration: `${s.dur}s`,
                animationDelay: `${s.delay}s`,
              }}
            />
          ))}
        </span>
      )}
      {/* 日间：舒展分散、错落高低的全景软云（纯矢量零实时滤镜，移动端 60fps） */}
      <span className="d1-sky-day">
        <svg
          className="d1-cloud-svg"
          viewBox="0 0 180 126"
          preserveAspectRatio="xMidYMin meet"
        >
          {/* 左中轻薄云朵（承接左卡云丝，位置轻扬不压标题） */}
          <g className="d1-cloud-back">
            <path d="M16,44 C10,44 7,40 8,35 C9,31 13,28 18,29 C21,24 28,22 34,25 C39,27 41,31 41,34 C45,35 48,38 47,42 C46,44 42,45 37,45 L16,44 Z" />
          </g>
          {/* 中上蓬松主云（高空主视觉，与左卡形成错位节奏） */}
          <g className="d1-cloud-front">
            <ellipse
              className="d1-cloud-shadow"
              cx="96"
              cy="34"
              rx="27"
              ry="4.5"
            />
            <path
              className="d1-cloud-fill"
              d="M69,32 C61,32 57,27 58,21 C59,16 64,12 70,13 C73,6 81,3 90,5 C96,6 100,10 102,14 C106,11 112,12 117,15 C121,19 123,24 120,29 C118,32 114,32 109,32 L69,32 Z"
            />
          </g>
          {/* 右中柔和远云（落在右侧留白区，拉开纵深） */}
          <g className="d1-cloud-mid">
            <path d="M132,63 C126,63 123,60 124,55 C125,52 129,49 134,50 C137,46 143,45 148,47 C152,49 154,53 154,56 C158,57 160,59 159,62 C158,63 154,64 150,64 L132,63 Z" />
          </g>
        </svg>
      </span>

      {/* 夜间：舒展分散、疏密有致的整片星空 */}
      <span className="d1-sky-night">
        <svg
          className="d1-stars-svg"
          viewBox="0 0 180 126"
          preserveAspectRatio="xMidYMin meet"
        >
          {/* 左上轻闪小星 */}
          <path
            className="d1-star-shape is-sub"
            d="M34,15 Q35.6,22 43,23.8 Q35.6,25.5 34,32.5 Q32.4,25.5 25,23.8 Q32.4,22 34,15 Z"
          />
          {/* 右上柔和主星 */}
          <path
            className="d1-star-shape is-main"
            d="M134,11 Q136.3,21.5 147,24 Q136.3,26.5 134,37 Q131.7,26.5 121,24 Q131.7,21.5 134,11 Z"
          />
          {/* 中部轻落小星 */}
          <path
            className="d1-star-shape is-tiny"
            d="M84,33 Q85.1,37.8 90,39 Q85.1,40.2 84,45 Q82.9,40.2 78,39 Q82.9,37.8 84,33 Z"
          />
          {/* 右下留白处星光（散落天空纵深，完全避开左侧文案） */}
          <path
            className="d1-star-shape is-tiny is-soft"
            d="M148,66 Q149.1,70.5 154,71.6 Q149.1,72.8 148,77.2 Q146.9,72.8 142,71.6 Q146.9,70.5 148,66 Z"
          />
          {/* 错落散开的粉糯星点 */}
          <circle className="d1-star-dot is-d1" cx="76" cy="14" r="2.0" />
          <circle className="d1-star-dot is-d3" cx="164" cy="44" r="2.0" />
          <circle className="d1-star-dot is-d2" cx="16" cy="43" r="1.7" />
          <circle className="d1-star-dot is-d1 is-soft" cx="118" cy="92" r="1.7" />
        </svg>
      </span>
    </span>
  );
}

/**
 * 广场公共情绪海 · 蜡笔漂流瓶场景：
 * 三层油画棒海浪 + 随浪轻晃的蜡笔玻璃漂流瓶（内装暖纸卷） + 夜间星光与暖纸微光。
 */
export function CrayonDriftSeaScene({
  tall = false,
  bottleState = "idle",
}: {
  tall?: boolean;
  bottleState?: "idle" | "pending" | "cooldown";
}) {
  return (
    <span
      className={`d1-sea-scene d1-drift-scene${tall ? " is-tall" : ""} is-${bottleState}`}
      aria-hidden="true"
    >
      {/* 夜间高空微闪小星点（零实时滤镜，纯 GPU 合成） */}
      <svg
        className="d1-drift-night-stars"
        viewBox="0 0 360 110"
        preserveAspectRatio="xMidYMin slice"
      >
        <path
          className="d1-star-shape is-sub"
          d="M276,16 Q277.6,23 284.5,24.6 Q277.6,26.2 276,33.2 Q274.4,26.2 267.5,24.6 Q274.4,23 276,16 Z"
        />
        <path
          className="d1-star-shape is-tiny"
          d="M322,34 Q323.1,38.4 327.6,39.4 Q323.1,40.4 322,44.8 Q320.9,40.4 316.4,39.4 Q320.9,38.4 322,34 Z"
        />
        <circle className="d1-star-dot is-d1" cx="236" cy="24" r="1.9" />
        <circle className="d1-star-dot is-d2" cx="302" cy="18" r="1.6" />
        <circle className="d1-star-dot is-d3" cx="204" cy="40" r="1.5" />
        <circle className="d1-star-dot is-d1 is-soft" cx="340" cy="22" r="1.7" />
      </svg>

      {/* 日间柔和远云 */}
      <svg
        className="d1-drift-day-clouds"
        viewBox="0 0 360 100"
        preserveAspectRatio="xMidYMin slice"
      >
        <g className="d1-cloud-back">
          <path d="M212,34 C206,34 203,30 204,25 C205,21 209,18 214,19 C217,14 224,12 230,15 C235,17 237,21 237,24 C241,25 244,28 243,32 C242,34 238,35 233,35 L212,34 Z" />
        </g>
        <g className="d1-cloud-front">
          <path
            className="d1-cloud-fill"
            d="M276,42 C269,42 266,38 267,33 C268,28 272,25 277,26 C280,19 287,16 295,18 C300,19 304,23 305,26 C309,24 314,25 318,28 C321,31 323,36 320,39 C318,41 314,42 310,42 L276,42 Z"
          />
        </g>
      </svg>

      {/* 浪尖微光与蜡笔水珠 */}
      <span className="d1-sea-sparkles">
        {SEA_SPARKLES.map((s, idx) => (
          <i
            key={idx}
            className="d1-sea-sparkle"
            style={{
              left: `${s.left}%`,
              bottom: `${s.bottom}px`,
              width: `${s.size}px`,
              height: `${s.size}px`,
              animationDuration: `${s.dur}s`,
              animationDelay: `${s.delay}s`,
            }}
          />
        ))}
      </span>

      {/* 后层与中层海浪 */}
      <span className="d1-sea-layer is-back">
        <svg viewBox="0 0 800 58" preserveAspectRatio="none">
          <g filter="url(#d1-crayon-rough)">
            <path
              className="d1-sea-wave-back"
              d="M0,26 Q50,15 100,25 T200,24 T300,26 T400,26 Q450,15 500,25 T600,24 T700,26 T800,26 L800,60 L0,60 Z"
            />
          </g>
        </svg>
      </span>

      <span className="d1-sea-layer is-mid">
        <svg viewBox="0 0 800 58" preserveAspectRatio="none">
          <g filter="url(#d1-crayon-rough)">
            <path
              className="d1-sea-wave-mid"
              d="M0,33 Q55,22 110,32 T220,33 T320,31 T400,33 Q455,22 510,32 T620,33 T720,31 T800,33 L800,60 L0,60 Z"
            />
          </g>
        </svg>
      </span>

      {/* 随海浪轻晃的手绘漂流瓶（纯 GPU transform 浮动，零逐帧滤镜重算） */}
      <svg
        className="d1-drift-bottle-svg"
        viewBox="0 0 84 84"
        aria-hidden="true"
      >
        <g className="d1-drift-bottle-float">
          {/* 倾斜浮在水面的玻璃瓶身 */}
          <g transform="rotate(24 44 46)">
            {/* 软木塞 */}
            <rect
              className="d1-bottle-cork"
              x="38"
              y="10"
              width="12"
              height="9"
              rx="2.6"
            />
            {/* 瓶颈 */}
            <path
              className="d1-bottle-glass"
              d="M36,18 L52,18 L50,27 C57,30 60,36 60,44 L60,64 C60,70 55,74 44,74 C33,74 28,70 28,64 L28,44 C28,36 31,30 38,27 Z"
            />
            {/* 瓶口一圈柔和描边 */}
            <rect
              className="d1-bottle-lip"
              x="35"
              y="17"
              width="18"
              height="4"
              rx="2"
            />
            {/* 瓶内微卷的暖米色信纸卷（夜间散发温暖纸光） */}
            <path
              className="d1-bottle-scroll"
              d="M36,36 C36,34 40,33 44,34 C48,35 51,37 51,39 L49,64 C49,66 45,67 41,66 C37,65 35,63 35,61 Z"
            />
            {/* 扎在信纸卷上的小红/浅绿小丝带 */}
            <path
              className="d1-bottle-ribbon"
              d="M35.5,49 C40,51 45,51 50,49"
              fill="none"
              strokeWidth="2.4"
              strokeLinecap="round"
            />
            {/* 玻璃高光 */}
            <path
              className="d1-bottle-shine"
              d="M33,40 C32.5,46 32.5,53 33.5,60"
              fill="none"
              strokeWidth="2.5"
              strokeLinecap="round"
            />
          </g>
        </g>
      </svg>

      {/* 前层海浪（轻柔包住瓶底，形成真实漂浮感） */}
      <span className="d1-sea-layer is-front">
        <svg viewBox="0 0 800 58" preserveAspectRatio="none">
          <g filter="url(#d1-crayon-rough)">
            <path
              className="d1-sea-wave-front"
              d="M0,40 Q48,30 100,39 T200,40 T300,38 T400,40 Q448,30 500,39 T600,40 T700,38 T800,40 L800,60 L0,60 Z"
            />
            <path
              className="d1-sea-foam"
              d="M0,40 Q48,30 100,39 T200,40 T300,38 T400,40 Q448,30 500,39 T600,40 T700,38 T800,40"
              fill="none"
              strokeWidth="3"
              strokeLinecap="round"
            />
          </g>
        </svg>
      </span>
    </span>
  );
}

/**
 * 「说句心里话」动态蜡笔场景：
 * 手绘暖米色封蜡信封随呼吸轻浮，细碎虚线信迹牵起两枚暖珊瑚小心心缓步升空；
 * 夜间封蜡与星点泛起温润玫瑰金微光。
 */
export function CrayonHeartLetterScene() {
  return (
    <span className="d1-choice-fx is-letter" aria-hidden="true">
      <svg
        className="d1-choice-svg"
        viewBox="0 0 180 124"
        preserveAspectRatio="xMaxYMax meet"
      >
        {/* 轻柔手绘飞信虚线轨 */}
        <path
          className="d1-letter-trail"
          d="M84,96 C96,82 104,68 118,62"
          fill="none"
          strokeWidth="2.1"
          strokeDasharray="4 5"
          strokeLinecap="round"
        />
        {/* 漂浮的小心心（轻缓上升呼吸） */}
        <path
          className="d1-letter-heart is-h1"
          d="M150,41 C150,37.8 145.4,37 144.2,40 C143,37 138.4,37.8 138.4,41 C138.4,44.8 144.2,48.4 144.2,48.4 C144.2,48.4 150,44.8 150,41 Z"
        />
        <path
          className="d1-letter-heart is-h2"
          d="M126,33 C126,30.8 122.9,30.2 122.1,32.3 C121.3,30.2 118.2,30.8 118.2,33 C118.2,35.6 122.1,38.1 122.1,38.1 C122.1,38.1 126,35.6 126,33 Z"
        />
        {/* 微闪暖星点（日间柔和、夜间玫瑰金发光） */}
        <path
          className="d1-choice-spark is-s1"
          d="M161,21 Q162.1,25.5 166.5,26.5 Q162.1,27.5 161,32 Q159.9,27.5 155.5,26.5 Q159.9,25.5 161,21 Z"
        />
        <circle className="d1-choice-dot is-d1" cx="105" cy="24" r="2.1" />
        <circle className="d1-choice-dot is-d2" cx="166" cy="54" r="1.8" />

        {/* 微微倾斜的手绘暖信封（柔缓浮动） */}
        <g className="d1-letter-envelope-float">
          <g transform="translate(136 86) rotate(-7)">
            {/* 纸下软影 */}
            <ellipse
              className="d1-letter-shadow"
              cx="2"
              cy="25"
              rx="25"
              ry="4.5"
            />
            {/* 信封本体 */}
            <rect
              className="d1-letter-paper"
              x="-28"
              y="-19"
              width="56"
              height="38"
              rx="7"
            />
            {/* 信封折盖 */}
            <path
              className="d1-letter-flap"
              d="M-26,-16 L0,3 L26,-16"
              fill="none"
              strokeWidth="2.4"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
            {/* 底角柔和折线 */}
            <path
              className="d1-letter-crease"
              d="M-25,16 L-8,2 M25,16 L8,2"
              fill="none"
              strokeWidth="1.7"
              strokeLinecap="round"
            />
            {/* 珊瑚红心形火漆印 */}
            <circle className="d1-letter-seal-bg" cx="0" cy="3.5" r="7.5" />
            <path
              className="d1-letter-seal-heart"
              d="M3.4,2.4 C3.4,0.6 0.8,0.2 0,1.9 C-0.8,0.2 -3.4,0.6 -3.4,2.4 C-3.4,4.5 0,6.6 0,6.6 C0,6.6 3.4,4.5 3.4,2.4 Z"
            />
          </g>
        </g>
      </svg>
    </span>
  );
}

/**
 * 「发个小邀请」动态蜡笔场景：
 * 两只并肩的手绘蜡笔暖茶杯轻飘袅袅热气与四芒小星，象征「约个时间见一面」；
 * 夜间热气与星芒泛起温润灯火微光。
 */
export function CrayonInviteScene() {
  return (
    <span className="d1-choice-fx is-invite" aria-hidden="true">
      <svg
        className="d1-choice-svg"
        viewBox="0 0 180 124"
        preserveAspectRatio="xMaxYMax meet"
      >
        {/* 轻闪微星点 */}
        <path
          className="d1-choice-spark is-s2"
          d="M156,22 Q157.3,27.2 162.5,28.5 Q157.3,29.8 156,35 Q154.7,29.8 149.5,28.5 Q154.7,27.2 156,22 Z"
        />
        <circle className="d1-choice-dot is-d2" cx="114" cy="24" r="2.0" />
        <circle className="d1-choice-dot is-d1" cx="166" cy="52" r="1.7" />

        {/* 袅袅上升的茶香热气 */}
        <path
          className="d1-cup-steam is-st1"
          d="M119,64 C116,56 123,51 120,42"
          fill="none"
          strokeWidth="2.3"
          strokeLinecap="round"
        />
        <path
          className="d1-cup-steam is-st2"
          d="M148,61 C145,53 152,48 149,39"
          fill="none"
          strokeWidth="2.3"
          strokeLinecap="round"
        />
        <path
          className="d1-cup-steam is-st3"
          d="M134,58 C132,51 137,46 135,38"
          fill="none"
          strokeWidth="1.9"
          strokeLinecap="round"
        />

        {/* 桌面柔和杯底影 */}
        <ellipse
          className="d1-cup-shadow"
          cx="135"
          cy="106"
          rx="34"
          ry="5"
        />

        {/* 左杯：暖米色陶瓷小杯 */}
        <g className="d1-cup-left">
          <path
            className="d1-cup-handle-a"
            d="M107,81 C100,81 99,93 107,93"
            fill="none"
            strokeWidth="2.8"
            strokeLinecap="round"
          />
          <path
            className="d1-cup-body-a"
            d="M107,74 L132,74 L130,96 C129.5,102 125,105 119.5,105 C114,105 109.5,102 109,96 Z"
          />
          <ellipse className="d1-cup-tea" cx="119.5" cy="74.5" rx="12" ry="3.2" />
          {/* 杯身小叶点缀 */}
          <circle className="d1-cup-motif-a" cx="119.5" cy="89" r="3.4" />
        </g>

        {/* 右杯：淡鼠尾草/月蓝陶瓷小杯（微倾呼应） */}
        <g className="d1-cup-right">
          <path
            className="d1-cup-handle-b"
            d="M161,79 C168,79 169,91 161,91"
            fill="none"
            strokeWidth="2.8"
            strokeLinecap="round"
          />
          <path
            className="d1-cup-body-b"
            d="M136,72 L161,72 L159,95 C158.5,101 154,104 148.5,104 C143,104 138.5,101 138,95 Z"
          />
          <ellipse className="d1-cup-tea" cx="148.5" cy="72.5" rx="12" ry="3.2" />
          {/* 杯身暖星点缀 */}
          <path
            className="d1-cup-motif-b"
            d="M148.5,84 Q149.4,87.4 152.5,88.2 Q149.4,89 148.5,92.4 Q147.6,89 144.5,88.2 Q147.6,87.4 148.5,84 Z"
          />
        </g>
      </svg>
    </span>
  );
}

const WIND_LEAVES = [
  { top: 14, size: 15, dur: 7.4, delay: -1.2, rot: -18, sway: 10, alt: false },
  { top: 38, size: 12, dur: 8.6, delay: -4.5, rot: 22, sway: -9, alt: true },
  { top: 62, size: 14, dur: 7.9, delay: -2.8, rot: -26, sway: 12, alt: false },
  { top: 24, size: 11, dur: 9.2, delay: -6.1, rot: 14, sway: -8, alt: true },
  { top: 52, size: 13, dur: 8.1, delay: -0.4, rot: -12, sway: 8, alt: false },
  { top: 74, size: 10.5, dur: 9.6, delay: -5.2, rot: 28, sway: -7, alt: true },
] as const;

/**
 * 「和 Mango 聊聊」专属动态场景（零实时噪点滤镜，纯 GPU 合成高帧率）：
 * 1. 柔缓手绘微风弧线 + 随风旋落的手绘叶子（日间清新绿叶，夜间发光金黄叶）
 * 2. 贴着按钮底边坐稳等待的官方形象动态狗猫（背后柔影消除漂浮感，还原尖猫耳/大垂狗耳比例与鼻侧黑色胡须）
 */
export function CrayonWindLeafScene() {
  return (
    <>
      <span className="d1-wind-scene" aria-hidden="true">
        {/* 两条轻柔手绘风痕弧线（纯矢量描边，免逐帧滤镜重算） */}
        <svg
          className="d1-wind-streams"
          viewBox="0 0 360 104"
          preserveAspectRatio="none"
        >
          <path
            className="d1-wind-arc is-a"
            d="M-12,34 C58,20 124,44 196,28 C236,19 266,26 286,32"
            fill="none"
            strokeWidth="2.1"
            strokeLinecap="round"
          />
          <path
            className="d1-wind-arc is-b"
            d="M16,74 C88,60 148,84 220,66 C248,59 272,62 292,68"
            fill="none"
            strokeWidth="1.8"
            strokeLinecap="round"
          />
        </svg>

        {/* 随风轻飘翻卷的手绘叶子（纯 GPU transform 合成，零实时滤镜开销） */}
        <span className="d1-wind-leaves">
          {WIND_LEAVES.map((leaf, idx) => (
            <svg
              key={idx}
              className={`d1-wind-leaf${leaf.alt ? " is-alt" : ""}`}
              viewBox="0 0 24 18"
              style={{
                top: `${leaf.top}%`,
                width: `${leaf.size}px`,
                height: `${Math.round(leaf.size * 0.78)}px`,
                animationDuration: `${leaf.dur}s`,
                animationDelay: `${leaf.delay}s`,
                ["--d1-leaf-rot" as string]: `${leaf.rot}deg`,
                ["--d1-leaf-sway" as string]: `${leaf.sway}px`,
              }}
            >
              <path
                className="d1-wind-leaf-body"
                d="M2,11.2 C4.8,3.2 13.8,1.2 22,4.2 C19.2,12.8 10.8,16.8 2,11.2 Z"
              />
              <path
                className="d1-wind-leaf-vein"
                d="M3.5,10.5 C9,8.5 14.5,6.8 19.5,5.2"
                fill="none"
                strokeWidth="1.35"
                strokeLinecap="round"
              />
            </svg>
          ))}
        </span>
      </span>

      {/* 贴着按钮底边坐稳等待的官方形象手绘动态狗猫（背后柔影落地、双耳比例与鼻侧黑色胡须对齐官方设定） */}
      <svg
        className="d1-mango-lean-svg"
        viewBox="0 0 132 104"
        preserveAspectRatio="xMaxYMax meet"
        aria-hidden="true"
      >
        <defs>
          <linearGradient
            id="d1-mango-fur-day"
            x1="0%"
            y1="15%"
            x2="100%"
            y2="85%"
          >
            <stop offset="0%" stopColor="#fffef9" />
            <stop offset="76%" stopColor="#faf6ec" />
            <stop offset="100%" stopColor="#eee9dc" />
          </linearGradient>
          <linearGradient
            id="d1-mango-fur-night"
            x1="0%"
            y1="15%"
            x2="100%"
            y2="85%"
          >
            <stop offset="0%" stopColor="#f6f2e6" />
            <stop offset="72%" stopColor="#e6eaf0" />
            <stop offset="100%" stopColor="#cfd8e4" />
          </linearGradient>
          <radialGradient
            id="d1-mango-back-shadow-day"
            cx="45%"
            cy="68%"
            r="58%"
          >
            <stop offset="0%" stopColor="#35523e" stopOpacity="0.16" />
            <stop offset="56%" stopColor="#35523e" stopOpacity="0.07" />
            <stop offset="100%" stopColor="#35523e" stopOpacity="0" />
          </radialGradient>
          <radialGradient
            id="d1-mango-back-shadow-night"
            cx="45%"
            cy="68%"
            r="58%"
          >
            <stop offset="0%" stopColor="#05080d" stopOpacity="0.48" />
            <stop offset="58%" stopColor="#05080d" stopOpacity="0.2" />
            <stop offset="100%" stopColor="#05080d" stopOpacity="0" />
          </radialGradient>
        </defs>

        {/* 画在身后的柔和靠坐投影（落在角色后背与右后侧，紧贴按钮底边，消除漂浮感） */}
        <ellipse
          className="d1-mango-back-shadow"
          cx="94"
          cy="86"
          rx="32"
          ry="21"
        />

        <g className="d1-mango-lean-body-wrap">
          {/* 右侧臀后探出的饱满小尾巴（贴近底边轻柔摇摆） */}
          <path
            className="d1-mango-lean-tail is-right-tail"
            d="M96,95.5 C107.5,96 113.5,89 109.2,84.2 C105.8,80.8 100.5,85.2 97.5,90.5"
          />

          {/* 紧凑圆润的坐姿小身体（下移紧贴按钮底部边缘坐稳） */}
          <path
            className="d1-mango-lean-fill d1-mango-lean-ink"
            d="M68,69.5 C64,77 64,90 69.5,97.5 L94.5,97.5 C100,90 100,77 96,69.5 Z"
          />

          {/* 向前伸出的两只圆滚滚坐姿小脚掌，底缘紧贴按钮底部边缘 (y≈102.5) */}
          <path
            className="d1-mango-lean-fill d1-mango-lean-ink"
            d="M63.5,85.5 C57.2,88.8 58.2,100.2 67.2,101.4 C74.2,102 78.2,96.4 75.8,90.2 C73.8,85.4 68.2,83.8 63.5,85.5 Z"
          />
          <path
            className="d1-mango-lean-fill d1-mango-lean-ink"
            d="M81,87 C74.8,90.5 76,101.6 85.5,102.4 C93,102.8 97.6,97 95,90.8 C92.6,85.8 86.2,85 81,87 Z"
          />

          {/* 轻搭在身前小腿上方的一对圆润小短手 */}
          <path
            className="d1-mango-lean-fill d1-mango-lean-ink"
            d="M64.5,75.2 C58.8,77.2 59.8,85.2 66.4,85.6 C71.2,85.8 74.2,82.2 72.4,77.8"
          />
          <path
            className="d1-mango-lean-fill d1-mango-lean-ink"
            d="M84,76.2 C78.6,78.2 79.6,86 86,86.4 C90.8,86.6 93.6,83 91.8,78.8"
          />

          {/* 标志性颈部两片小叶领巾（紧贴右颈下方，日间鼠尾草绿，夜间暖金微光） */}
          <g className="d1-mango-lean-scarf">
            <path
              className="d1-mango-lean-leaf"
              d="M90.5,69.5 C86.5,73.2 87.5,78.8 91.5,79.4 C95,78.8 95.2,73.5 93,69.5 Z"
            />
            <path
              className="d1-mango-lean-leaf is-sub"
              d="M93,69.5 C97.5,68.8 101.8,71.2 100.4,74.8 C98.6,76.8 94.6,74.5 93,71.2 Z"
            />
          </g>

          {/* 官方比例宽面包头部（高圆润左尖猫耳 + 外扬饱满大垂狗耳 + 鼻子两侧黑色短胡须） */}
          <g className="d1-mango-lean-head">
            {/* 宽面包头 + 饱满高挺左猫耳 */}
            <path
              className="d1-mango-lean-fill d1-mango-lean-ink"
              d="M59,39.5 L60.2,19.8 C60.5,14.8 65.4,14.2 69.2,18.6 L76.8,29.5 C84.2,28.5 92.2,28.8 99,30.2 C107.8,33.5 111.2,44.2 109.2,55.5 C107.2,65.2 98.2,70.8 84.8,71.4 C69.8,72 58.6,67.5 55.2,58.6 C52.4,51.8 54,44.2 59,39.5 Z"
            />

            {/* 左猫耳内侧标志性深色实心小三角 */}
            <path
              className="d1-mango-lean-solid"
              d="M64.2,32.5 L64.8,22.2 L71.2,29.8 Z"
            />

            {/* 标志性大垂狗耳（高位外展、饱满圆润下垂至脸颊高度，随微风轻摆） */}
            <path
              className="d1-mango-lean-ear"
              d="M95.5,29.8 C102.5,21.5 112.5,24 116.8,34.5 C120.2,43.2 117.5,52.8 110.2,53.2 C104.2,53.5 101.2,46.8 100.2,37.8"
            />

            {/* 竖椭圆形双眼（带温柔自然眨眼动效） */}
            <g className="d1-mango-lean-eyes">
              <ellipse
                className="d1-mango-lean-solid"
                cx="72.8"
                cy="49.2"
                rx="2.35"
                ry="4.1"
              />
              <ellipse
                className="d1-mango-lean-solid"
                cx="89.4"
                cy="48.4"
                rx="2.35"
                ry="4.1"
              />
            </g>

            {/* 标志性斜椭圆形大鼻子（严格无猫嘴） */}
            <ellipse
              className="d1-mango-lean-solid"
              cx="80.6"
              cy="57"
              rx="6.1"
              ry="3.9"
              transform="rotate(-21 80.6 57)"
            />

            {/* 鼻子两侧标志性黑色短毛/胡须（严格对齐官方设定） */}
            <path
              className="d1-mango-lean-whisker"
              d="M60.2,56.5 L64.8,56.0 M61.0,61.4 L65.2,59.8"
            />
            <path
              className="d1-mango-lean-whisker"
              d="M96.8,53.8 L101.4,53.0 M97.0,57.8 L101.4,59.2"
            />
          </g>
        </g>
      </svg>
    </>
  );
}
