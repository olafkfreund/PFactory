/** @vitest-environment jsdom */
// Each switch on these pages is named after what it changes.
import { expect, it, vi } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { fireEvent, render, screen } from '@testing-library/react';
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

async function renderMcp(updateProjectEnv: ReturnType<typeof vi.fn>) {
  (window as unknown as { API: unknown }).API = {
    getProjectEnv: vi.fn().mockResolvedValue({ success: true, data: { mcpServers: {}, graphitiProviderConfig: {} } }),
    updateProjectEnv,
  };
  useProjectStore.setState({ projects: [project], selectedProjectId: '1' });
  render(<AgentTools />);
  await screen.findAllByRole('switch');
}

it.each([
  ['context7', 'context7Enabled', false],
  ['graphiti', 'graphitiEnabled', false],
  ['playwright', 'playwrightEnabled', true],
])('the %s switch is named after its server and changes only that one', async (server, key, value) => {
  const updateProjectEnv = vi.fn().mockResolvedValue({ success: true });
  await renderMcp(updateProjectEnv);

  fireEvent.click(screen.getByRole('switch', { name: `settings:mcp.servers.${server}.name` }));

  expect(updateProjectEnv).toHaveBeenCalledWith('1', { mcpServers: { [key]: value } });
});

it('names the built-in server switch, which is fixed', async () => {
  await renderMcp(vi.fn());
  expect(screen.getByRole('switch', { name: 'settings:mcp.servers.autoClaude.name' })).toBeDisabled();
});

it.each([
  ['projectSections.general.useClaudeMd', { useClaudeMd: false }],
  ['Enable Remote Control by default', { remoteControlByDefault: true }],
  ['Delegate coding to Copilot for new tasks by default', { delegateByDefault: true }],
  ['On Task Complete', { notifications: { onTaskComplete: !settings.notifications.onTaskComplete } }],
  ['On Task Failed', { notifications: { onTaskFailed: !settings.notifications.onTaskFailed } }],
  ['On Review Needed', { notifications: { onReviewNeeded: !settings.notifications.onReviewNeeded } }],
  ['Sound', { notifications: { sound: !settings.notifications.sound } }],
])('the "%s" switch changes its own setting', (name, change) => {
  const setSettings = vi.fn();
  render(
    <GeneralSettings
      project={project}
      settings={settings}
      setSettings={setSettings}
      versionInfo={null}
      isCheckingVersion={false}
      isUpdating={false}
      handleInitialize={vi.fn()}
    />,
  );

  fireEvent.click(screen.getByRole('switch', { name }));

  const notifications = { ...settings.notifications, ...('notifications' in change ? change.notifications : {}) };
  expect(setSettings).toHaveBeenCalledWith({ ...settings, ...change, notifications });
});
