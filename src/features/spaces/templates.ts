import type { Space } from "../../lib/domain";
export const templates: Record<
  Space["type"],
  { description: string; prompt: string; card: string }
> = {
  couple: {
    description: "一起安排日常，也留时间给自己。",
    prompt: "安排下一次相处",
    card: "这周找个晚上，一起散步吧。",
  },
  friend: {
    description: "记下近况，约好下次见面。",
    prompt: "商量下次见面",
    card: "这周想约你喝杯咖啡，聊聊近况。",
  },
  roommate: {
    description: "分工与生活习惯，一起商量。",
    prompt: "商量家务与作息",
    card: "想和你一起定下这周的打扫时间。",
  },
  family: {
    description: "安排家庭日常，保留各自的记录。",
    prompt: "安排家庭日常",
    card: "这周找个方便的时间，一起吃顿饭吧。",
  },
  partner: {
    description: "对齐期待，确认分工。",
    prompt: "确认分工与时间",
    card: "想一起确认下一步的分工和时间。",
  },
  custom: {
    description: "用你们的方式相处。",
    prompt: "商量一个共同安排",
    card: "想找个合适的时间，聊聊我们的共同安排。",
  },
};
