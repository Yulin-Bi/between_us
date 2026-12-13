/** 统一加载指示：三个呼吸圆点，替代裸文本加载态。
 *  label 仅用于屏幕阅读器；默认不渲染可见文字。compact 用于行内小场景。 */
export function Loading({
  label,
  compact = false,
}: {
  label?: string;
  compact?: boolean;
}) {
  return (
    <div
      className={"loading-indicator" + (compact ? " compact" : "")}
      role="status"
      aria-label={label ?? "正在加载"}
    >
      <span className="loading-dots" aria-hidden="true">
        <i />
        <i />
        <i />
      </span>
    </div>
  );
}
