/** 首个有效内容到达前的轻量等待动画（纯 CSS，深浅色自适应）。 */
export function StreamingIndicator() {
  return (
    <span className="chat-typing" aria-label="Mango 正在想">
      <i />
      <i />
      <i />
    </span>
  );
}
