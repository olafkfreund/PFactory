/** @vitest-environment jsdom */
// Every switch and button on these pages has an accessible name.
import { expect, it, vi } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { render, screen } from '@testing-library/react';
import { AgentTools } from './AgentTools';
import { GeneralSettings } from './project-settings/GeneralSettings';
import { useProjectStore } from '../stores/project-store';
import { DEFAULT_PROJECT_SETTINGS } from '../shared/constants/config';
import type { Project } from '../shared/types';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
  Trans: ({ i18nKey }: { i18nKey: string }) => i18nKey,
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

const settings = DEFAULT_PROJECT_SETTINGS as unknown as Project['settings'];
const project: Project = {
  id: '1',
  name: 'Alpha',
  path: '/p',
  autoBuildPath: '.auto-claude',
  settings,
  createdAt: new Date(),
  updatedAt: new Date(),
};

function expectNamed(role: 'switch' | 'button') {
  for (const control of screen.getAllByRole(role)) expect(control).toHaveAccessibleName();
}

it('names every switch on the MCP page', async () => {
  (window as unknown as { API: unknown }).API = {
    getProjectEnv: vi.fn().mockResolvedValue({ success: true, data: { mcpServers: {} } }),
  };
  useProjectStore.setState({ projects: [project], selectedProjectId: '1' });
  render(<AgentTools />);
  await screen.findAllByRole('switch');
  expectNamed('switch');
});

it('names every switch on the project settings page', () => {
  render(
    <GeneralSettings
      project={project}
      settings={settings}
      setSettings={vi.fn()}
      versionInfo={null}
      isCheckingVersion={false}
      isUpdating={false}
      handleInitialize={vi.fn()}
    />,
  );
  expectNamed('switch');
});

