/**
 * @vitest-environment jsdom
 *
 * #1359: a criterion with an example block keeps its line breaks in both previews.
 */

import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

import { translate } from './i18n-mock';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: translate }),
}));

import { PipelinePanel } from '../PipelinePanel';
import type { PlanSession } from '../../../shared/types/plan';

const BLOCK = 'exactly these lines:\n\n    requests: 3';

const session = {
  plan: { title: 'Tool', description: '', criteria: [{ id: 'AC1', text: BLOCK }] },
  epic: { children: [{ key: 'C1', title: 'Build', kind: 'feature', labels: [], depends_on: [], body: '', acceptance_criteria: [BLOCK] }] },
  artifacts: [],
} as unknown as PlanSession;

const holding = () =>
  screen.getAllByText((_, el) => el?.textContent === BLOCK && el.tagName === 'SPAN');

describe('PipelinePanel', () => {
  it('keeps the line breaks of a criterion', () => {
    render(<PipelinePanel session={session} />);
    fireEvent.click(screen.getByRole('button', { name: /Build/ }));

    const previews = holding();
    expect(previews).toHaveLength(2);
    previews.forEach((el) => expect(el.className).toContain('whitespace-pre-wrap'));
  });
});
