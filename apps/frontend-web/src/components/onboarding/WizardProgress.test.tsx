import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { WizardProgress } from './WizardProgress';

const steps = [
  { id: 'welcome', label: 'Welcome', completed: true },
  { id: 'auth', label: 'Sign in', completed: false },
  { id: 'done', label: 'Done', completed: false },
];

describe('WizardProgress', () => {
  it('announces a labelled list with the current and completed steps', () => {
    render(<WizardProgress currentStep={1} steps={steps} />);

    const list = screen.getByRole('list', { name: 'wizard.progressLabel' });
    const items = within(list).getAllByRole('listitem');
    expect(items).toHaveLength(3);

    expect(items.map((item) => item.getAttribute('aria-current'))).toEqual([null, 'step', null]);
    expect(within(items[0]).getByText(/wizard\.stepCompleted/)).toBeInTheDocument();
    expect(within(items[1]).queryByText(/wizard\.stepCompleted/)).toBeNull();
    expect(within(items[2]).queryByText(/wizard\.stepCompleted/)).toBeNull();
  });
});
