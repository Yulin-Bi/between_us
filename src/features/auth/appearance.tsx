import { useEffect, useState } from "react";
type Theme = "light" | "dark";
export function ThemeSetting() {
  const [dark, setDark] = useState(() =>
    document.documentElement.dataset.theme
      ? document.documentElement.dataset.theme === "dark"
      : matchMedia("(prefers-color-scheme: dark)").matches,
  );
  const [error, setError] = useState("");
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
  }, [dark]);
  return (
    <>
      <div className="settings-rows">
        <label className="permission-row">
          <span>
            <strong>夜间模式</strong>
            <small>为夜晚留一点柔和的光</small>
          </span>
          <input
            type="checkbox"
            role="switch"
            aria-label="夜间模式"
            checked={dark}
            onChange={(e) => {
              const value = e.target.checked;
              setDark(value);
              try {
                localStorage.setItem(
                  "zhijian-appearance",
                  value ? "dark" : "light",
                );
                setError("");
              } catch {
                setError("当前浏览器无法保存外观偏好。");
              }
            }}
          />
        </label>
      </div>
      {error && <p role="status">{error}</p>}
    </>
  );
}
export function restoreAppearance() {
  try {
    const value = localStorage.getItem("zhijian-appearance") as Theme | null;
    if (value === "light" || value === "dark")
      document.documentElement.dataset.theme = value;
  } catch {
    /* System appearance remains available. */
  }
}
