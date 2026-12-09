/* Learnings (plugin) on the reactor page: lessons filed today in the brain row and the brain panel. */
AFK.on('reactor.brain', (v) => `+${v.learnings_today || 0} today`);
AFK.on('reactor.brain.cells', (v) => `<div><span>LEARNED</span><b style="color:${RC.a}">+${v.learnings_today || 0}</b></div>`);
