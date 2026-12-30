import { beforeEach, describe, it, expect } from 'vitest';
import { findProjectByRef, parseRoute, projectPath, projectSlugs, slugify } from '../project-route';
import type { Project } from '../../shared/types';

const proj = (id: string, name: string, createdAt: string, slug?: string): Project =>
  ({ id, name, slug, path: `/p/${id}`, createdAt: new Date(createdAt) }) as unknown as Project;
beforeEach(() => localStorage.clear());

describe('slugify', () => {
  it('normalizes and falls back to the id', () => {
    expect(slugify('My  Project_1!', 'x')).toBe('my-project-1');
    expect(slugify('Café', 'x')).toBe('cafe');
    expect(slugify('日本', 'abc123')).toBe('abc123');
  });
});

describe('projectSlugs', () => {
  it('suffixes every member of a collision group', () => {
    const a = proj('aaaaaaaa-1', 'Demo', '2026-01-01');
    const b = proj('bbbbbbbb-2', 'Demo', '2026-02-01');
    expect(projectSlugs([b, a]).get(a.id)).toBe('demo-aaaaaaaa');
    expect(projectSlugs([b, a]).get(b.id)).toBe('demo-bbbbbbbb');
  });
  it('final slugs are unique even for adversarial names', () => {
    const ps = [
      proj('aaaaaaaa-1', 'Demo', '2026-01-01'),
      proj('bbbbbbbb-2', 'Demo', '2026-02-01'),
      proj('cccccccc-3', 'Demo bbbbbbbb', '2026-03-01'),
    ];
    const slugs = [...projectSlugs(ps).values()];
    expect(new Set(slugs).size).toBe(3);
  });
  it('treats backend and derived slugs as one collision group', () => {
    const a = proj('a1', 'Demo', '2026-01-01');
    const b = proj('b2', 'Other', '2026-02-01', 'demo');
    expect(projectSlugs([a, b]).get('b2')).toBe('demo-b2');
    expect(projectSlugs([a, b]).get('a1')).not.toBe('demo');
  });
  it('uses id order for equal creation dates and retries a taken suffix', () => {
    const a = proj('aaaaaaaa-1', 'Demo', '2026-01-01');
    const b = proj('bbbbbbbb-2', 'Demo', '2026-01-01');
    const c = proj('c', 'Other', '2026-01-01', 'demo-bbbbbbbb');
    expect(projectSlugs([b, c, a]).get(a.id)).toBe('demo-aaaaaaaa');
    expect(projectSlugs([b, c, a]).get(b.id)).toBe('demo-bbbbbbbb-2');
  });
});

describe('findProjectByRef', () => {
  const a = proj('id-a', 'Alpha App', '2026-01-01');
  const b = proj('id-b', 'Beta', '2026-01-02', 'beta-x');
  it('resolves canonical slug, id and alias', () => {
    expect(findProjectByRef([a, b], 'alpha-app')?.id).toBe('id-a');
    expect(findProjectByRef([a, b], 'ID-A')?.id).toBe('id-a');
    expect(findProjectByRef([a, b], 'beta-x')?.id).toBe('id-b');
    expect(findProjectByRef([a, b], 'beta')).toBeUndefined();
    expect(findProjectByRef([a, b], 'nope')).toBeUndefined();
  });
});

describe('findProjectByRef collision aliases', () => {
  it('a suffixed slug keeps resolving after the older twin is removed', () => {
    const a = proj('aaaaaaaa-1', 'Demo', '2026-01-01');
    const b = proj('bbbbbbbb-2', 'Demo', '2026-02-01');
    expect(findProjectByRef([a, b], 'demo-bbbbbbbb')?.id).toBe(b.id);
    expect(findProjectByRef([b], 'demo-bbbbbbbb')?.id).toBe(b.id);
    expect(findProjectByRef([b], 'demo')?.id).toBe(b.id);
  });
  it('always accepts a project id even when it collides with a name', () => {
    const a = proj('id-a', 'Alpha', '2026-01-01');
    const b = proj('alpha', 'Beta', '2026-01-02');
    const c = proj('id-c', 'Other', '2026-01-03', 'beta');
    expect(findProjectByRef([a, b], 'alpha')?.id).toBe(b.id);
    expect(findProjectByRef([b, c], 'beta')).toBeUndefined();
  });
});

// #3869: an old browser and a new one open the same project for the same address.
describe('the current list wins over browser memory (#3869)', () => {
  const a = proj('aaaaaaaa-1', 'Demo', '2026-01-01');
  const b = proj('bbbbbbbb-2', 'Demo', '2026-02-01');
  it.each([['removed twin', [a]], ['old collision', [a, b]]])('%s', (_label, before) => {
    projectSlugs(before);
    expect(findProjectByRef([b], 'demo')?.id).toBe(b.id);
    expect(projectSlugs([b]).get(b.id)).toBe('demo');
  });
  it('opens a collision link in a new browser after the twin is removed', () => {
    expect(findProjectByRef([b], 'demo-bbbbbbbb')?.id).toBe(b.id);
  });
  it('never passes a suffixed link on to a project whose id starts the same', () => {
    const one = proj('gitlab-group-one-api', 'api', '2026-01-01');
    const two = proj('gitlab-group-two-api', 'api', '2026-02-01');
    const before = projectSlugs([one, two]);
    expect(findProjectByRef([two], before.get(one.id) ?? '')).toBeUndefined();
    expect(findProjectByRef([two], before.get(two.id) ?? '')?.id).toBe(two.id);
    expect(findProjectByRef([two], 'api-gitlab-g')?.id).toBe(two.id);
  });
  it('does not guess when two projects are named like the link', () => {
    const named = [proj('c1', 'Demo bbbbbbbb', '2026-01-01'), proj('c2', 'Demo bbbbbbbb', '2026-01-01')];
    expect(findProjectByRef([b, ...named], 'demo-bbbbbbbb')).toBeUndefined();
  });
});

describe('parseRoute', () => {
  it('parses project routes and defaults the view', () => {
    expect(parseRoute('/p/alpha')).toEqual({ kind: 'project', ref: 'alpha', view: 'planning' });
    expect(parseRoute('/p/alpha/terminals')).toEqual({ kind: 'project', ref: 'alpha', view: 'terminals' });
    expect(parseRoute('/p/alpha/editor')).toEqual({ kind: 'project', ref: 'alpha', view: 'editor' });
    expect(parseRoute('/p/alpha/pfactory')).toEqual({ kind: 'project', ref: 'alpha', view: 'pfactory' });
    expect(parseRoute('/p/alpha/cloud')).toEqual({ kind: 'project', ref: 'alpha', view: 'cloud' });
    expect(parseRoute('/p/alpha/settings')).toEqual({ kind: 'project', ref: 'alpha', view: 'settings' });
    expect(parseRoute('/p/alpha/settings/plan-sources')).toEqual({
      kind: 'project',
      ref: 'alpha',
      view: 'settings',
      subview: 'plan-sources',
    });
    expect(parseRoute('/p/alpha/bogus')).toEqual({ kind: 'project', ref: 'alpha', view: 'planning' });
    expect(parseRoute('/p/a%20b')).toMatchObject({ ref: 'a b' });
    expect(parseRoute('/p/%E0%A4%A')).toMatchObject({ kind: 'project' });
  });
  it('parses the other routes', () => {
    expect(parseRoute('/projects')).toEqual({ kind: 'projects' });
    expect(parseRoute('/projects/')).toEqual({ kind: 'projects' });
    expect(parseRoute('/preferences')).toEqual({ kind: 'preferences' });
    expect(parseRoute('/')).toEqual({ kind: 'home' });
    expect(parseRoute('/whatever')).toEqual({ kind: 'home' });
  });
  it('projectPath round-trips', () => {
    expect(projectPath('a b', 'terminals')).toBe('/p/a%20b/terminals');
    expect(projectPath('alpha', 'settings', 'plan-sources')).toBe('/p/alpha/settings/plan-sources');
    expect(projectPath('x')).toBe('/p/x');
    expect(projectPath('x', 'planning')).toBe('/p/x');
  });
});
