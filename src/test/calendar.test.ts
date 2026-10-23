import { it,expect } from 'vitest';
import {dayKey,monthDays,monthShift,monthOffset} from '../features/reviews/dates';
it('日历按北京时间跨日与闰年/月边界',()=>{expect(dayKey('2026-10-18T16:00:00Z')).toBe('2026-10-19');expect(dayKey('2026-10-18T15:59:59Z')).toBe('2026-10-18');expect(monthDays('2024-02')).toHaveLength(29);expect(monthDays('2026-02')).toHaveLength(28);expect(monthShift('2026-12',1)).toBe('2027-01');expect(monthShift('2026-01',-1)).toBe('2025-12');expect(monthOffset('2026-06')).toBe(0);});
