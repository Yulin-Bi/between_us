-- 开发阶段清理：时间格式从自由文本改为 ISO 日期，旧卡片数据全部清空。
truncate public.relationship_wish_cards cascade;
