# 数据库权限测试

`npm test` 中的 `src/test/database.test.ts` 在 PGlite 的实际 PostgreSQL 引擎执行原始迁移与 A/B/C 越权测试。auth.users 和 auth.uid() 使用与 JWT subject 等价的测试夹具，测试请求使用 authenticated/anon 数据库角色。

这验证表权限、RLS 和事务 SQL；不验证 Supabase 网关 JWT、Realtime 网络权限或真正的并发连接。生产验收必须再在本地 Supabase/专用测试项目执行三账号与并发邀请测试，不能将嵌入式测试当作完整云端通过。
