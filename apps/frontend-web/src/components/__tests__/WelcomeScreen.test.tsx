/** @vitest-environment jsdom */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import type { Project } from '../../shared/types';
import '../../shared/i18n';
import { WelcomeScreen } from '../WelcomeScreen';

const project = {
  id: 'p1',
  name: 'Alpha App',
  path: '/home/nonroot/.pfactory/workspaces/x',
  autoBuildPath: '',
  updatedAt: new Date(),
} as Project;

describe('WelcomeScreen', () => {
  it('shows planning copy and recent projects without their path', () => {
    render(
      <WelcomeScreen
        projects={[project]}
        onNewProject={vi.fn()}
        onOpenProject={vi.fn()}
        onSelectProject={vi.fn()}
      />
    );
    expect(screen.getByText('Alpha App')).toBeInTheDocument();
    expect(screen.queryByText(/\.pfactory\/workspaces/)).toBeNull();
    expect(
      screen.getByText('Plan software with AI agents, then hand the approved plan to AIFactory')
    ).toBeInTheDocument();
  });
});
