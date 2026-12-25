/** #1299: check-new starts the runs on the server, so the page must not start them again. */
import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useAutoFix } from './useAutoFix';

describe('useAutoFix', () => {
  afterEach(() => vi.useRealTimers());

  it('does not send a second start for the issues check-new started', async () => {
    vi.useFakeTimers();
    const startAutoFix = vi.fn();
    const checkNewIssues = vi.fn().mockResolvedValue([{ number: 1 }]);
    const off = () => () => {};
    Object.assign(window, {
      API: {
        github: {
          getAutoFixConfig: vi.fn().mockResolvedValue({ enabled: true }),
          getAutoFixQueue: vi.fn().mockResolvedValue([]),
          getBatches: vi.fn().mockResolvedValue([]),
          onAutoFixComplete: off,
          onBatchProgress: off,
          onBatchComplete: off,
          onBatchError: off,
          checkNewIssues,
          startAutoFix,
        },
      },
    });

    const { result } = renderHook(() => useAutoFix('p1'));
    await act(() => vi.advanceTimersByTimeAsync(0)); // config loads, interval starts
    await act(() => vi.advanceTimersByTimeAsync(5 * 60 * 1000));
    await act(() => result.current.checkForNewIssues());

    expect(checkNewIssues).toHaveBeenCalledTimes(2);
    expect(startAutoFix).not.toHaveBeenCalled();
  });
});
