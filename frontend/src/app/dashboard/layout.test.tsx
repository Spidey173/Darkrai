import { render, screen } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import DashboardLayout from './layout';
import { clearDemoMode } from '../../lib/demo';

const replaceMock = vi.fn();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: replaceMock }),
  usePathname: () => '/dashboard',
}));

describe('DashboardLayout avatar fallback & demo mode', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    replaceMock.mockReset();
    sessionStorage.clear();
    clearDemoMode();
    window.history.replaceState({}, '', '/dashboard');
  });

  it('displays DK fallback initials when user profile has no avatar or username', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({
          github_username: '',
          email: null,
          avatar_url: null,
        }),
      })
    );

    render(
      <DashboardLayout>
        <div>Dashboard Child</div>
      </DashboardLayout>
    );

    expect(await screen.findByText('Dashboard Child')).toBeInTheDocument();
    expect(screen.getByText('DK')).toBeInTheDocument();
    expect(screen.queryByText('CF')).not.toBeInTheDocument();
  });

  it('enables explicit read-only demo mode via ?demo=1 without backend auth redirect', async () => {
    window.history.replaceState({}, '', '/dashboard?demo=1');
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    render(
      <DashboardLayout>
        <div>Demo Content</div>
      </DashboardLayout>
    );

    expect(await screen.findByText('Demo Content')).toBeInTheDocument();
    expect(screen.getByText('Read-Only Demo Mode')).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(replaceMock).not.toHaveBeenCalled();
  });
});
