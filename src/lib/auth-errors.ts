export function authErrorMessage(error: unknown, action: "signup" | "login" | "profile" | "reset") {
  const e = error as { code?: string; status?: number; message?: string } | null;
  if (e?.code === "over_email_send_rate_limit" || /email rate limit/i.test(e?.message ?? ""))
    return action === "reset"
      ? "重置邮件发送额度已用完，请等待额度恢复后再试；连续点击不会加快发送。"
      : "注册邮件发送额度已用完，请等待额度恢复后再试；连续点击不会加快发送。";
  if (e?.status === 429 || e?.code === "over_request_rate_limit")
    return "请求过于频繁，请稍后再试，避免连续点击。";
  if (e?.code === "user_already_exists" || e?.status === 422 && action === "signup" || /already been registered|already exists/i.test(e?.message ?? ""))
    return "这个邮箱已经注册过了，请直接用密码登录。";
  if (e?.code === "email_not_confirmed") return "邮箱尚未确认，请先打开确认邮件，再回来登录。";
  if (e?.code === "email_address_not_authorized") return "当前邮件服务不允许向此邮箱发送确认邮件，请联系开发者配置邮件服务。";
  if (e?.status === 0 || /network|fetch|timeout/i.test(e?.message ?? ""))
    return action === "signup" ? "未收到注册响应，请先检查确认邮件，稍后再试，避免重复发送。" : action === "profile" ? "网络响应中断，暂时无法确认是否保存；修改内容已保留，请稍后重试。" : "网络连接失败，请稍后重试。";
  if (/NICKNAME_TAKEN|23505|unique/i.test(e?.message ?? "") && action === "profile")
    return "这个昵称已经被别人用啦，换一个试试吧。";
  if (/NICKNAME_TOO_LONG/i.test(e?.message ?? "") && action === "profile")
    return "昵称最多 9 个字，请精简后再保存。";
  if (/AVATAR_LOCKED/i.test(e?.message ?? "") && action === "profile")
    return "该往期限定头像仅对已获赠用户开放，请选择其他头像。";
  if (e?.code === "invalid_credentials") return "邮箱或密码不正确，请检查后重试。";
  return action === "profile"
    ? "资料未能保存，修改内容已保留，请稍后重试。"
    : action === "reset"
      ? "密码未能重置，请检查验证码与新密码后重试。"
      : "请求未成功，请检查邮箱、密码及邮箱确认状态后重试。";
}

export function authIsRateLimited(error: unknown) {
  const e = error as { status?: number; code?: string } | null;
  return e?.status === 429 || e?.code === "over_email_send_rate_limit" || e?.code === "over_request_rate_limit";
}
