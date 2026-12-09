// A deliberately tiny router. Routes are `router.get(pattern, guard, handler)`
// where `guard` must come from requireRole() -- registration fails otherwise,
// so nobody can add an endpoint and forget to think about who may call it.

export const ROLE_GUARD = Symbol('shelf.roleGuard');

function compile(pattern) {
  const segments = pattern.split('/').filter(Boolean);
  return segments.map((s) => (s.startsWith(':') ? { param: s.slice(1) } : { literal: s }));
}

function decodeSegment(s) {
  try {
    return decodeURIComponent(s);
  } catch {
    return null;
  }
}

export function createRouter() {
  const routes = [];

  function add(method, pattern, ...handlers) {
    const guard = handlers[0];
    if (typeof guard !== 'function' || !guard[ROLE_GUARD]) {
      throw new Error(`route ${method} ${pattern}: first handler must be requireRole(...)`);
    }
    if (handlers.length < 2) throw new Error(`route ${method} ${pattern}: missing handler`);
    routes.push({ method, pattern, parts: compile(pattern), handlers, role: guard[ROLE_GUARD] });
  }

  /**
   * Find the route for a request. Returns { route, params }, or
   * { allowed: [...] } when the path exists under other methods, or null.
   */
  function match(method, pathname) {
    const segs = pathname.split('/').filter(Boolean);
    const allowed = [];
    for (const route of routes) {
      if (route.parts.length !== segs.length) continue;
      const params = {};
      let ok = true;
      for (let i = 0; i < segs.length; i++) {
        const part = route.parts[i];
        if (part.literal !== undefined) {
          if (part.literal !== segs[i]) {
            ok = false;
            break;
          }
        } else {
          const value = decodeSegment(segs[i]);
          if (value === null || value === '') {
            ok = false;
            break;
          }
          params[part.param] = value;
        }
      }
      if (!ok) continue;
      if (route.method === method || (method === 'HEAD' && route.method === 'GET')) return { route, params };
      allowed.push(route.method);
    }
    return allowed.length ? { allowed } : null;
  }

  return {
    routes,
    match,
    get: (p, ...h) => add('GET', p, ...h),
    post: (p, ...h) => add('POST', p, ...h),
    put: (p, ...h) => add('PUT', p, ...h),
    patch: (p, ...h) => add('PATCH', p, ...h),
    delete: (p, ...h) => add('DELETE', p, ...h),
  };
}
