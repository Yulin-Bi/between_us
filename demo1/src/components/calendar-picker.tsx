import { useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Icon } from "./ui/icons";
import {
  dayKey,
  monthDays,
  monthOffset,
  monthShift,
} from "../features/reviews/dates";
import { friendlyDateLabel } from "../lib/date-groups";

export type CalendarSheetProps = {
  month: string;
  selected?: string;
  today?: string;
  onMonthChange: (nextMonth: string) => void;
  onSelect: (day: string) => void;
  /** 仅标记有记录的日子（默认暖色小圆点）；复杂场景可用 renderDots 覆盖。 */
  activeDays?: ReadonlySet<string>;
  renderDots?: (day: string) => ReactNode;
  dayAriaLabel?: (day: string) => string;
  legend?: ReactNode;
  loading?: boolean;
};

/**
 * 与「生活日历」完全同源的通用月历卡片：
 * 保持同一套 .calendar-sheet / .calendar-grid / .calendar-dots 视觉与无障碍契约。
 */
export function CalendarSheet({
  month,
  selected,
  today: todayProp,
  onMonthChange,
  onSelect,
  activeDays,
  renderDots,
  dayAriaLabel,
  legend,
  loading,
}: CalendarSheetProps) {
  const today = todayProp ?? dayKey(new Date());
  const days = monthDays(month);
  return (
    <section
      className="calendar-sheet"
      aria-label="选择日期"
      aria-busy={loading || undefined}
    >
      <div className="calendar-toolbar">
        <button
          type="button"
          aria-label="上个月"
          onClick={() => onMonthChange(monthShift(month, -1))}
        >
          <Icon name="back" size={20} />
        </button>
        <h2>
          {Number(month.slice(0, 4))} 年 {Number(month.slice(5))} 月
        </h2>
        <button
          type="button"
          aria-label="下个月"
          onClick={() => onMonthChange(monthShift(month, 1))}
        >
          <Icon name="next" size={20} />
        </button>
      </div>
      <div className="calendar-week" aria-hidden="true">
        {"一二三四五六日".split("").map((d) => (
          <span key={d}>{d}</span>
        ))}
      </div>
      <div className="calendar-grid">
        {Array.from({ length: monthOffset(month) }, (_, i) => (
          <span key={"blank" + i} />
        ))}
        {days.map((day) => {
          const hasRecord = activeDays?.has(day) ?? false;
          const dots = renderDots ? (
            renderDots(day)
          ) : hasRecord ? (
            <i className="dot-record" />
          ) : null;
          return (
            <button
              key={day}
              type="button"
              aria-label={
                dayAriaLabel
                  ? dayAriaLabel(day)
                  : `${day}${hasRecord ? "，有记录" : ""}`
              }
              aria-pressed={selected === day}
              aria-current={day === today ? "date" : undefined}
              onClick={() => onSelect(day)}
            >
              <span>{Number(day.slice(-2))}</span>
              <span className="calendar-dots" aria-hidden="true">
                {dots}
              </span>
            </button>
          );
        })}
      </div>
      {legend}
    </section>
  );
}

/**
 * 列表页通用的按日期筛选按钮 + 弹出「生活日历」同款选日弹窗。
 * 只有点开弹窗时才通知父组件当前浏览月份，便于按需轻查该月有记录的日期。
 */
export function DateFilterButton({
  value,
  onChange,
  activeDays,
  loadingDays,
  daysError,
  onRetryDays,
  onMonthChange,
  onOpenChange,
  label = "按日期",
}: {
  value?: string;
  onChange: (day?: string) => void;
  activeDays?: ReadonlySet<string>;
  loadingDays?: boolean;
  daysError?: Error | null;
  onRetryDays?: () => void;
  onMonthChange?: (month: string) => void;
  onOpenChange?: (open: boolean) => void;
  label?: string;
}) {
  const today = dayKey(new Date());
  const [open, setOpen] = useState(false);
  const [month, setMonth] = useState(() => (value ?? today).slice(0, 7));

  const setPopupOpen = (next: boolean) => {
    setOpen(next);
    onOpenChange?.(next);
    if (next) {
      const targetMonth = (value ?? today).slice(0, 7);
      setMonth(targetMonth);
      onMonthChange?.(targetMonth);
    }
  };

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        onOpenChange?.(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onOpenChange]);

  const changeMonth = (nextMonth: string) => {
    setMonth(nextMonth);
    onMonthChange?.(nextMonth);
  };

  const modal =
    open && typeof document !== "undefined"
      ? createPortal(
          <div
            className="calendar-modal-backdrop"
            role="presentation"
            onClick={(e) => {
              if (e.target === e.currentTarget) setPopupOpen(false);
            }}
          >
            <div
              className="calendar-modal"
              role="dialog"
              aria-modal="true"
              aria-label="按日期筛选"
            >
              <header className="calendar-modal-head">
                <h3>选择日期</h3>
                <div className="calendar-modal-actions">
                  <button
                    type="button"
                    className="text-action"
                    onClick={() => {
                      onChange(today);
                      setPopupOpen(false);
                    }}
                  >
                    今天
                  </button>
                  {value && (
                    <button
                      type="button"
                      className="text-action"
                      onClick={() => {
                        onChange(undefined);
                        setPopupOpen(false);
                      }}
                    >
                      查看全部
                    </button>
                  )}
                  <button
                    type="button"
                    className="calendar-modal-close"
                    aria-label="关闭日历"
                    onClick={() => setPopupOpen(false)}
                  >
                    ×
                  </button>
                </div>
              </header>
              {daysError && (
                <p role="alert">
                  记录日期读取失败。
                  <button type="button" className="text-action" onClick={onRetryDays}>重试</button>
                </p>
              )}
              <CalendarSheet
                month={month}
                selected={value}
                today={today}
                loading={loadingDays}
                activeDays={activeDays}
                onMonthChange={changeMonth}
                onSelect={(day) => {
                  onChange(day);
                  setPopupOpen(false);
                }}
                legend={
                  <div className="calendar-legend">
                    <span>
                      <i className="dot-record" />
                      有记录的日期
                    </span>
                  </div>
                }
              />
            </div>
          </div>,
          document.body,
        )
      : null;

  return (
    <span className={`date-filter-wrap${value ? " is-active" : ""}`}>
      <button
        type="button"
        className={`date-filter-pill${value ? " is-active" : ""}`}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => setPopupOpen(true)}
      >
        <Icon name="calendar" size={16} />
        <span>{value ? friendlyDateLabel(value) : label}</span>
      </button>
      {value && (
        <button
          type="button"
          className="date-filter-clear"
          aria-label="清除日期筛选"
          title="查看全部日期"
          onClick={() => onChange(undefined)}
        >
          ×
        </button>
      )}
      {modal}
    </span>
  );
}

const WEEKDAYS_ZH = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

function formatPickerDate(day: string, today: string) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day);
  if (!m) return day;
  const y = Number(m[1]);
  const mo = Number(m[2]);
  const d = Number(m[3]);
  const wd = WEEKDAYS_ZH[new Date(y, mo - 1, d).getDay()] ?? "";
  const base = `${y}年${mo}月${d}日`;
  if (day === today) return `${base} · 今天`;
  return wd ? `${base} · ${wd}` : base;
}

/**
 * 表单内通用的「选择日期」控件：点击弹出与「生活日历」完全同源的选日弹窗，
 * 替代样式割裂的原生 <input type="date">。
 */
export function DatePickerField({
  value,
  onChange,
  disabled,
  placeholder = "不设日期，点击从日历选择",
  ariaLabel = "选择日期",
  clearable = true,
}: {
  value: string;
  onChange: (day: string) => void;
  disabled?: boolean;
  placeholder?: string;
  ariaLabel?: string;
  clearable?: boolean;
}) {
  const today = dayKey(new Date());
  const [open, setOpen] = useState(false);
  const [month, setMonth] = useState(() => (value || today).slice(0, 7));

  const openModal = () => {
    if (disabled) return;
    setMonth((value || today).slice(0, 7));
    setOpen(true);
  };

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  const modal =
    open && typeof document !== "undefined"
      ? createPortal(
          <div
            className="calendar-modal-backdrop"
            role="presentation"
            onClick={(e) => {
              if (e.target === e.currentTarget) setOpen(false);
            }}
          >
            <div
              className="calendar-modal"
              role="dialog"
              aria-modal="true"
              aria-label={ariaLabel}
            >
              <header className="calendar-modal-head">
                <h3>选择日期</h3>
                <div className="calendar-modal-actions">
                  <button
                    type="button"
                    className="text-action"
                    onClick={() => {
                      onChange(today);
                      setOpen(false);
                    }}
                  >
                    今天
                  </button>
                  {clearable && value && (
                    <button
                      type="button"
                      className="text-action"
                      onClick={() => {
                        onChange("");
                        setOpen(false);
                      }}
                    >
                      清除
                    </button>
                  )}
                  <button
                    type="button"
                    className="calendar-modal-close"
                    aria-label="关闭日历"
                    onClick={() => setOpen(false)}
                  >
                    ×
                  </button>
                </div>
              </header>
              <CalendarSheet
                month={month}
                selected={value || undefined}
                today={today}
                onMonthChange={setMonth}
                onSelect={(day) => {
                  onChange(day);
                  setOpen(false);
                }}
              />
            </div>
          </div>,
          document.body,
        )
      : null;

  return (
    <div className={`d1-date-field${value ? " has-value" : ""}`}>
      <button
        type="button"
        className="d1-date-field-trigger"
        disabled={disabled}
        aria-label={ariaLabel}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={openModal}
      >
        <Icon name="calendar" size={18} />
        <span className="d1-date-field-text">
          {value ? formatPickerDate(value, today) : placeholder}
        </span>
        {(!value || !clearable) && (
          <Icon name="next" size={14} className="d1-date-field-chevron" />
        )}
      </button>
      {clearable && value && !disabled && (
        <button
          type="button"
          className="d1-date-field-clear"
          aria-label="清除日期"
          title="清除日期"
          onClick={() => onChange("")}
        >
          ×
        </button>
      )}
      {modal}
    </div>
  );
}
