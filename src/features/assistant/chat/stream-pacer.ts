/**
 * 流式打字机的节奏控制。
 *
 * 目标：文字看起来是"一点点写出来"的，但不要让每个 30ms 都触发一次整条消息列表的渲染。
 * 64ms 一帧（约 15.6 次/秒）在手机上仍然是连续的字流，渲染次数却只有原来的约一半。
 */
export const PAINT_INTERVAL_MS = 64;

/** 每毫秒显示的字符数：约 48 字/秒。 */
const CHARS_PER_MS = 0.048;

/** 落后太多时按比例追赶，避免长回复要等十几秒才显示完。 */
const CATCH_UP_THRESHOLD = 90;
const CATCH_UP_RATIO = 0.09;

/**
 * 计算这一帧应该显示到第几个字符。
 * 纯函数，便于用单元测试固定节奏，不必启动浏览器。
 */
export function nextPaintLength(
  shown: number,
  targetLength: number,
  elapsedMs: number,
): number {
  const remaining = targetLength - shown;
  if (remaining <= 0) return shown;
  const step = Math.max(1, Math.floor(elapsedMs * CHARS_PER_MS));
  const catchUp =
    remaining > CATCH_UP_THRESHOLD ? Math.ceil(remaining * CATCH_UP_RATIO) : 0;
  return Math.min(targetLength, shown + Math.max(step, catchUp));
}

/** 不把代理对（emoji 等）从中间截断。 */
export function safeSliceEnd(text: string, end: number): number {
  if (end <= 0 || end >= text.length) return end;
  return /[\uD800-\uDBFF]/.test(text[end - 1]) ? end + 1 : end;
}
