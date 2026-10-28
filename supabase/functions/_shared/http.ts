import { withSupabase, type SupabaseContext } from "@supabase/server";
import { ApiError } from "./errors.ts";
export { ApiError } from "./errors.ts";
const messages: Record<string, string> = {
  NO_RECORDS: "还没有可分析的记录，先写下一条吧。",
  FORBIDDEN: "没有访问权限",
  SPACE_FULL: "空间已有两名成员",
  PEER_REQUIRED: "邀请对方加入后，就可以发送意愿卡。",
  INVITE_INVALID: "邀请无效",
  INVITE_EXPIRED_OR_USED: "邀请已过期、撤销或使用",
  ALREADY_MEMBER: "你已经在此空间",
  RATE_LIMITED: "请求过于频繁或今日额度已用完",
  MODEL_NOT_CONFIGURED: "服务端尚未配置模型",
  MODEL_UNAVAILABLE: "模型暂不可用，请稍后重试",
  INVALID_INPUT: "输入格式不正确",
  CONFLICT: "状态已变化，请刷新后重试",
  REQUEST_MISMATCH: "请求内容已变化，请重新发送",
};
type Handler = (req: Request, ctx: SupabaseContext) => Promise<Response>;
export function serve(handler: Handler) {
  const secured = withSupabase({ auth: "user" }, handler);
  // 浏览器来源放行表：本地开发、Capacitor 打包壳（Android https://localhost、iOS capacitor://localhost），
  // 以及 APP_ORIGIN 环境变量（逗号分隔，可配线上域名）。只回显在表内的来源。
  const extraOrigins = (Deno.env.get("APP_ORIGIN") ?? "")
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean);
  const allowedOrigins = new Set([
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "http://127.0.0.1:5174",
    "http://localhost:5174",
    "https://localhost",
    "capacitor://localhost",
    ...extraOrigins,
  ]);
  const fallbackOrigin = extraOrigins[0] ?? "http://127.0.0.1:5173";
  Deno.serve(async (req: Request) => {
    const requestOrigin = req.headers.get("origin") ?? "";
    const origin = allowedOrigins.has(requestOrigin)
      ? requestOrigin
      : fallbackOrigin;
    const headers = {
      "Access-Control-Allow-Origin": origin,
      "Access-Control-Allow-Headers":
        "authorization,apikey,content-type,x-client-info",
      "Access-Control-Allow-Methods": "POST,OPTIONS",
      Vary: "Origin",
    };
    if (req.method === "OPTIONS")
      return new Response(null, { status: 204, headers });
    const requestId = crypto.randomUUID();
    try {
      if (req.method !== "POST") throw new ApiError("METHOD_NOT_ALLOWED", 405);
      if (requestOrigin && !allowedOrigins.has(requestOrigin))
        throw new ApiError("FORBIDDEN", 403);
      const body = await req.text();
      if (body.length > 16000) throw new ApiError("INVALID_INPUT", 413);
      const forwarded = new Request(req.url, {
        method: "POST",
        headers: req.headers,
        body,
        signal: req.signal,
      });
      const response = await secured(forwarded);
      if (!response.ok)
        return Response.json(
          {
            code:
              response.status === 401
                ? "UNAUTHENTICATED"
                : "SERVER_CONFIGURATION",
            message:
              response.status === 401
                ? "登录已过期，请重新登录"
                : "服务端配置暂不可用",
            requestId,
          },
          { status: response.status, headers },
        );
      for (const [key, value] of Object.entries(headers))
        response.headers.set(key, value);
      return response;
    } catch (error) {
      const code = error instanceof ApiError ? error.code : "INVALID_INPUT";
      return Response.json(
        {
          code,
          message: messages[code] ?? "操作失败，请检查输入后重试",
          requestId,
        },
        { status: error instanceof ApiError ? error.status : 400, headers },
      );
    }
  });
}
export function dbError(message: string): never {
  const code = Object.keys(messages).find((key) => message.includes(key));
  throw new ApiError(
    code ?? "CONFLICT",
    code === "RATE_LIMITED" ? 429 : code === "FORBIDDEN" ? 403 : 409,
  );
}
