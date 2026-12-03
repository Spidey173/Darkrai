import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { clearDemoMode, isDemoMode } from './demo';
import Home from '../app/page';
import OverviewPage from '../app/dashboard/page';
import ReposPage from '../app/dashboard/repos/page';
import RulesPage from '../app/dashboard/repos/[id]/rules/page';

const pushMock = vi.fn();
const replaceMock = vi.fn();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: pushMock, replace: replaceMock }),
  useParams: () => ({ id: 'demo-repo-1' }),
  usePathname: () => '/dashboard',
}));

describe('Read-Only Demo Mode & Landing CTA', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    pushMock.mockReset();
    replaceMock.mockReset();
    sessionStorage.clear();
    clearDemoMode();
    window.history.replaceState({}, '', '/');
    vi.stubGlobal('WebSocket', undefined);
    vi.stubGlobal('EventSource', undefined);
  });

  it('activates only when ?demo=1 is present and stays off for ordinary URLs', () => {
    window.history.replaceState({}, '', '/dashboard');
    expect(isDemoMode()).toBe(false);

    window.history.replaceState({}, '', '/dashboard?demo=1');
    expect(isDemoMode()).toBe(true);

    window.history.replaceState({}, '', '/dashboard?demo=0');
    expect(isDemoMode()).toBe(false);
  });

  it('renders Explore Read-Only Demo CTA on the landing page linking to /dashboard?demo=1', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: false });
    vi.stubGlobal('fetch', fetchMock);

    render(<Home />);

    const demoLink = await screen.findByRole('link', { name: /Explore read-only demo/i });
    expect(demoLink).toHaveAttribute('href', '/dashboard?demo=1');
    expect(screen.getByText(/Continue with GitHub/i)).toBeInTheDocument();
  });

  it('renders mock telemetry on Dashboard Overview in demo mode and blocks Replay DLQ mutations', async () => {
    const user = userEvent.setup();
    window.history.replaceState({}, '', '/dashboard?demo=1');
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    render(<OverviewPage />);

    expect(await screen.findByText('● Read-Only Demo')).toBeInTheDocument();
    expect(screen.getByText('14')).toBeInTheDocument(); // DEMO_STATS.total_events

    const replayBtn = screen.getByRole('button', { name: /Replay DLQ/i });
    expect(replayBtn).toBeDisabled();
    await user.click(replayBtn);

    // Zero backend requests should ever be issued in demo mode
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('renders mock repositories in demo mode with all mutating controls disabled', async () => {
    window.history.replaceState({}, '', '/dashboard/repos?demo=1');
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    render(<ReposPage />);

    expect(await screen.findByText('payments-api')).toBeInTheDocument();
    expect(screen.getByText('ml-pipeline')).toBeInTheDocument();

    expect(screen.getByRole('button', { name: /Add repository/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Configure Slack for payments-api/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Disconnect payments-api/i })).toBeDisabled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('renders mock rules in demo mode with create/edit/delete controls disabled', async () => {
    window.history.replaceState({}, '', '/dashboard/repos/demo-repo-1/rules?demo=1');
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    render(<RulesPage />);

    expect(await screen.findByText('PR AST Security & AI Review')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Read-Only Demo Mode/i })).toBeDisabled();
    expect(
      screen.getByRole('button', { name: /Edit rule "PR AST Security & AI Review"/i })
    ).toBeDisabled();
    expect(
      screen.getByRole('button', { name: /Delete rule "PR AST Security & AI Review"/i })
    ).toBeDisabled();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
