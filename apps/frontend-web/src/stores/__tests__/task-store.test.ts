import { afterEach, expect, it, vi } from 'vitest';
import type { Task } from '../../shared/types';
import { toast } from '../../hooks/use-toast';
import { loadTasks, startTask, useTaskStore } from '../task-store';

vi.mock('../../hooks/use-toast', () => ({ toast: vi.fn() }));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

it('ignores a superseded project task response', async () => {
  let resolveOld!: (value: { success: true; data: Task[] }) => void;
  let resolveNew!: (value: { success: true; data: Task[] }) => void;
  const oldResponse = new Promise<{ success: true; data: Task[] }>((resolve) => { resolveOld = resolve; });
  const newResponse = new Promise<{ success: true; data: Task[] }>((resolve) => { resolveNew = resolve; });
  vi.stubGlobal('API', { getTasks: vi.fn().mockReturnValueOnce(oldResponse).mockReturnValueOnce(newResponse) });

  const oldLoad = loadTasks('old');
  useTaskStore.getState().clearTasks();
  const newLoad = loadTasks('new');
  resolveOld({ success: true, data: [{ id: 'old-task' } as Task] });
  await oldLoad;
  expect(useTaskStore.getState().tasks).toEqual([]);
  expect(useTaskStore.getState().isLoading).toBe(true);

  resolveNew({ success: true, data: [{ id: 'new-task' } as Task] });
  await newLoad;
  expect(useTaskStore.getState().tasks.map((task) => task.id)).toEqual(['new-task']);
  expect(useTaskStore.getState().isLoading).toBe(false);
});

it('clearTasks invalidates an in-flight load without a replacement', async () => {
  let resolve!: (value: { success: true; data: Task[] }) => void;
  vi.stubGlobal('API', { getTasks: () => new Promise((done) => { resolve = done; }) });
  const load = loadTasks('old');
  useTaskStore.getState().clearTasks();
  resolve({ success: true, data: [{ id: 'stale' } as Task] });
  await load;
  expect(useTaskStore.getState().tasks).toEqual([]);
  expect(useTaskStore.getState().isLoading).toBe(false);
});

const card = { id: 't1', projectId: 'p1', status: 'backlog' } as Task;
const refusal = { success: false, error: 'Not started: why' };

async function start(answer: unknown, server: unknown = { success: false }) {
  const updateTaskStatus = vi.fn();
  vi.stubGlobal('API', {
    updateTaskStatus,
    startTask: vi.fn().mockResolvedValue(answer),
    getTasks: vi.fn().mockResolvedValue(server),
  });
  useTaskStore.setState({ tasks: [card] });

  await startTask('t1');

  // The page never writes a status: the server records its own.
  expect(updateTaskStatus).not.toHaveBeenCalled();
  return useTaskStore.getState().tasks[0];
}

it('a refused start shows the reason and the card where the server has it', async () => {
  const shown = await start(refusal, { success: true, data: [{ ...card, status: 'human_review' }] });

  expect(shown.status).toBe('human_review');
  expect(toast).toHaveBeenCalledWith(expect.objectContaining({ description: 'Not started: why' }));
});

it('a refused start leaves the card as it was when it cannot be read back', async () => {
  expect((await start(refusal)).status).toBe('backlog');
});

it('a duplicate click leaves the card as it was', async () => {
  const shown = await start(undefined);

  expect(shown.status).toBe('backlog');
  expect(shown.executionProgress).toBeUndefined();
  expect(toast).not.toHaveBeenCalled();
});

it('a successful start shows the card in progress', async () => {
  expect((await start({ success: true })).status).toBe('in_progress');
});
