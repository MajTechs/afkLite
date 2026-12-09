// v0 -> v1
// Data dirs from before meta.json existed (shelf 0.3 and older) only had
// members.json, books.json and loans.json, and members had no role.
export default {
  version: 1,
  name: 'initial',
  up(data, { now }) {
    const out = { ...data };
    for (const name of ['members', 'tokens', 'books', 'loans', 'holds']) {
      if (!Array.isArray(out[name])) out[name] = [];
    }
    out.members = out.members.map((m) => ({
      role: 'member',
      balanceCents: 0,
      createdAt: now,
      ...m,
    }));
    out.loans = out.loans.map((l) => ({ returnedAt: null, fineCents: 0, ...l }));
    return out;
  },
};
