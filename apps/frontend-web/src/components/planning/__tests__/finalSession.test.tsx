/**
 * An emitted or discarded plan is final: the panels offer no refused action (#1274).
 */

import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

import { ApprovalPanel } from '../ApprovalPanel';
import { PlanEditor } from '../PlanEditor';
import { AnnotationPanel } from '../AnnotationPanel';
import { ReadinessPanel } from '../ReadinessPanel';
import { isFailed } from '../PlanBoard';
import type { PlanSession, SessionSummary } from '../../../shared/types/plan';

function session(status: string): PlanSession {
  return {
    session_id: 's1',
    status,
    plan: { title: 'T', description: '', criteria: [] },
    review: { gates_passed: false, lenses: [], threshold: 0 },
  } as unknown as PlanSession;
}

describe.each(['emitted', 'discarded'])('a %s session', (status) => {
  it('has no approve or reject button and says why', () => {
    render(<ApprovalPanel session={session(status)} />);
    expect(screen.queryByTestId('approve-btn')).toBeNull();
    expect(screen.queryByTestId('reject-toggle-btn')).toBeNull();
    expect(screen.queryByTestId('gates-warning')).toBeNull();
    expect(screen.getByTestId('final-notice')).toHaveTextContent(`finalSession.${status}`);
  });

  it('cannot be re-processed from the editor', () => {
    render(<PlanEditor session={session(status)} />);
    expect(screen.getByTestId('reprocess-btn')).toBeDisabled();
    for (const field of screen.getAllByRole('textbox')) expect(field).toBeDisabled();
    expect(screen.getByTestId('final-notice')).toHaveTextContent(`finalSession.${status}`);
  });
});

const suggestion = { id: 'S1', mode: 'append_tag', replacement: 'r', suggestion: 's', severity: 'low' };
const readiness = {
  results: [{ check_id: 'c1', title: 'C', status: 'fail', hard: true, waivable: true, evidence: {} }],
  waivers: [],
  generated_at: '2026-01-01T00:00:00Z',
};

describe.each(['emitted', 'discarded'])('suggestions on a %s session', (status) => {
  it('cannot be applied', () => {
    const annotation = { suggestions: [suggestion], improved_markdown: '' };
    render(<AnnotationPanel session={{ ...session(status), annotation } as unknown as PlanSession} />);
    fireEvent.click(screen.getByTestId('accept-S1'));
    expect(screen.getByTestId('apply-suggestions-btn')).toBeDisabled();
    expect(screen.getByText(`finalSession.${status}`)).toBeInTheDocument();
  });

  it('says why when only manual suggestions are left', () => {
    const annotation = { suggestions: [{ ...suggestion, mode: 'manual' }], improved_markdown: '' };
    render(<AnnotationPanel session={{ ...session(status), annotation } as unknown as PlanSession} />);
    expect(screen.getByTestId('no-applicable-suggestions')).toHaveTextContent(`finalSession.${status}`);
  });
});

describe('a discarded session', () => {
  it('offers no waiver and says why', () => {
    const s = { ...session('discarded'), review: { readiness } } as unknown as PlanSession;
    render(<ReadinessPanel session={s} onUpdated={() => {}} />);
    // the button lives inside the row, which starts closed
    fireEvent.click(screen.getByRole('button', { expanded: false }));
    expect(screen.getByTestId('readiness-check-c1')).toBeInTheDocument();
    expect(screen.queryByTestId('waive-btn-c1')).toBeNull();
    expect(screen.getByTestId('final-notice')).toHaveTextContent('finalSession.discarded');
  });
});

describe('the board', () => {
  it('gives an emitted card with failed gates no re-run or dismiss', () => {
    expect(isFailed({ status: 'emitted', gates_passed: false } as SessionSummary)).toBe(false);
  });
});

describe('a rejected session', () => {
  it('can be re-processed', () => {
    render(<PlanEditor session={session('rejected')} />);
    expect(screen.getByTestId('reprocess-btn')).toBeEnabled();
  });
});
