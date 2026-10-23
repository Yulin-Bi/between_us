import { expect, it } from 'vitest';
import { authErrorMessage, authIsRateLimited } from '../lib/auth-errors';
it('distinguishes email quota, request throttling and uncertain network responses',()=>{
 expect(authErrorMessage({status:429,code:'over_email_send_rate_limit'},'signup')).toContain('邮件发送额度');
 expect(authErrorMessage({status:429},'profile')).toContain('请求过于频繁');
 expect(authErrorMessage({status:0},'signup')).toContain('先检查确认邮件');
 expect(authErrorMessage({status:0},'profile')).toContain('无法确认');
 expect(authIsRateLimited({status:429})).toBe(true);
 expect(authIsRateLimited({status:0})).toBe(false);
});
