import { render, screen } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import DashboardLayout from './layout';

const replaceMock = vi.fn();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: replaceMock }),
  usePathname: () => '/dashboard',
}));

describe('DashboardLayout avatar fallback', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    replaceMock.mockReset();
    sessionStorage.clear();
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
});
