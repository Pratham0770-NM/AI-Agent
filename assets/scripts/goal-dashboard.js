(() => {
  const selector = document.getElementById('goalAgentSelector');
  const dashboard = document.getElementById('goalDashboardRoot');
  const goalsPage = document.getElementById('goalsPage');
  if (!selector || !dashboard || !goalsPage) return;

  const STORAGE_KEY = 'bearx_goal_agent';
  const state = {
    agent: null,
    view: 'Goal Studio',
    goal: null,
    tasks: [],
    schedule: null,
    analytics: null,
    notifications: [],
    chat: [],
    chatDraft: '',
    retryChatIndex: null,
    chatOpen: false,
    busy: false,
    moving: false,
    activeTask: null,
    questions: [],
    verificationFeedback: null,
    justPassed: false,
    detailsDraft: '',
    deadline: '',
    addTaskOpen: false,
    skills: new Set(),
    lastReschedule: null,
    rescheduleMessage: '',
  };

  const escapeHtml = (value) => String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');

  function getSavedAgent() {
    try {
      const saved = window.localStorage.getItem(STORAGE_KEY);
      return saved === 'pathfinder' || saved === 'momentum' ? saved : null;
    } catch (error) {
      console.warn('BearX could not read the selected goal agent.', error);
      return null;
    }
  }

  function saveAgent(agent) {
    state.agent = agent;
    try {
      window.localStorage.setItem(STORAGE_KEY, agent);
    } catch (error) {
      console.warn('BearX could not save the selected goal agent.', error);
      showToast('Agent selected for this visit, but browser storage is unavailable.');
    }
  }

  function requireSignIn() {
    showToast('Sign in to save and manage goals.');
    openAuthModal();
  }

  async function request(path, options = {}) {
    if (!currentUser) {
      requireSignIn();
      throw new Error('Sign in is required to use Goal Studio.');
    }
    try {
      return await apiRequest(path, options);
    } catch (error) {
      if (error.status === 401) openAuthModal();
      const message = error.status === 404 && error.message === 'Not Found'
        ? `${path} is not available on the running backend. Restart BearX on port 8001 to load the current API routes.`
        : error.message || 'The goal request failed.';
      showToast(message);
      throw error;
    }
  }

  function isMomentum() {
    return state.agent === 'momentum';
  }

  function planSteps() {
    const plan = state.goal || {};
    return plan.task_plan || [];
  }

  function completionRatio() {
    if (!state.tasks.length) return 0;
    return Math.round((state.tasks.filter((task) => task.status === 'completed').length / state.tasks.length) * 100);
  }

  function switchToSelector() {
    if (state.busy || state.moving) {
      showToast('Wait for the current BearX action to finish before switching agents.');
      return;
    }
    const details = dashboard.querySelector('#goalDetails')?.value?.trim();
    const savedDetails = state.goal?.details?.trim();
    const hasUnsavedChanges = (details && details !== savedDetails) || state.skills.size > 0 || state.deadline;
    if (hasUnsavedChanges && !window.confirm('Switch agents? Your current unsaved draft will be discarded.')) {
      return;
    }
    state.agent = null;
    state.goal = null;
    state.tasks = [];
    state.schedule = null;
    state.analytics = null;
    state.notifications = [];
    state.chat = [];
    state.chatDraft = '';
    state.retryChatIndex = null;
    state.chatOpen = false;
    state.justPassed = false;
    state.skills.clear();
    state.view = 'Goal Studio';
    state.deadline = '';
    state.lastReschedule = null;
    state.rescheduleMessage = '';
    try {
      window.localStorage.removeItem(STORAGE_KEY);
    } catch (error) {
      console.warn('BearX could not clear the selected goal agent.', error);
    }
    dashboard.classList.add('hidden');
    selector.classList.remove('hidden');
    document.getElementById('workspaceCenter')?.classList.remove('goal-workspace-wide');
  }

  function renderPicker() {
    selector.classList.remove('hidden');
    dashboard.classList.add('hidden');
    document.getElementById('workspaceCenter')?.classList.remove('goal-workspace-wide');
  }

  async function openAgent(agent) {
    saveAgent(agent);
    state.view = 'Goal Studio';
    state.goal = null;
    state.tasks = [];
    state.schedule = null;
    state.analytics = null;
    state.notifications = [];
    state.chat = [];
    state.chatDraft = '';
    state.retryChatIndex = null;
    state.justPassed = false;
    state.skills.clear();
    state.deadline = '';
    state.lastReschedule = null;
    state.rescheduleMessage = '';
    selector.classList.add('hidden');
    dashboard.classList.remove('hidden');
    document.getElementById('workspaceCenter')?.classList.add('goal-workspace-wide');
    if (!currentUser) {
      render();
      requireSignIn();
      return;
    }
    await loadCurrentGoal();
  }

  async function loadCurrentGoal() {
    if (!state.agent || !currentUser) {
      render();
      return;
    }
    try {
      const result = await request(`/api/goals/current?agent=${encodeURIComponent(state.agent)}`);
      state.goal = result.goal;
      state.tasks = result.tasks || [];
      state.chat = result.chat || [];
      state.detailsDraft = result.goal?.details || '';
      state.deadline = result.goal?.target_deadline || '';
      state.chatOpen = false;
      await loadDashboardData();
      render();
    } catch (error) {
      if (error.message !== 'Sign in is required to use Goal Studio.') render();
    }
  }

  async function loadDashboardData() {
    const goalId = state.goal?.goalId || state.goal?.goal_id;
    if (!goalId || !currentUser) {
      state.schedule = null;
      state.analytics = null;
      state.notifications = [];
      return;
    }
    state.schedule = null;
    state.analytics = null;
    state.notifications = [];
    const id = encodeURIComponent(goalId);
    const results = await Promise.allSettled([
      request(`/api/schedule?goalId=${id}`),
      request(`/api/analytics?goalId=${id}`),
      request(`/api/notifications?goalId=${id}`),
    ]);
    if (results[0].status === 'fulfilled') state.schedule = results[0].value;
    if (results[1].status === 'fulfilled') state.analytics = results[1].value;
    if (results[2].status === 'fulfilled') state.notifications = results[2].value.notifications || [];
  }

  function agentLabel() {
    return isMomentum() ? 'Momentum' : 'Pathfinder';
  }

  function switchHeader(title, subtitle) {
    return `<header class="mb-5 flex flex-wrap items-start justify-between gap-3">
      <div>
        <p class="text-[10px] font-semibold uppercase tracking-[.2em] ${isMomentum() ? 'text-amber-300' : 'text-violet-300'}">BearX · ${agentLabel()}</p>
        <h1 class="mt-1 text-2xl font-semibold tracking-tight text-white sm:text-3xl">${escapeHtml(title)}</h1>
        <p class="mt-1 text-sm text-[#9b9daf]">${escapeHtml(subtitle)}</p>
      </div>
      <button type="button" data-action="switch-agent" ${state.busy || state.moving ? 'disabled' : ''} class="rounded-xl border border-white/10 bg-white/[0.04] px-3.5 py-2.5 text-xs font-medium text-gray-200 transition hover:bg-white/[0.08] disabled:cursor-wait disabled:opacity-50">← Switch Agent</button>
    </header>`;
  }

  function ringMarkup(progress) {
    const circumference = 2 * Math.PI * 22;
    return `<div class="flex items-center gap-2.5 rounded-2xl border border-white/[0.08] bg-white/[0.025] px-3 py-2">
      <svg class="goal-progress-ring h-12 w-12" viewBox="0 0 52 52" aria-label="${progress}% complete">
        <circle cx="26" cy="26" r="22" fill="none" stroke="rgba(255,255,255,.09)" stroke-width="4"></circle>
        <circle cx="26" cy="26" r="22" fill="none" stroke="${progress === 100 || state.justPassed ? '#34d399' : isMomentum() ? '#fbbf24' : '#a78bfa'}" stroke-width="4" stroke-linecap="round" stroke-dasharray="${circumference}" stroke-dashoffset="${circumference * (1 - progress / 100)}"></circle>
      </svg><span><b class="block text-sm text-white">${progress}%</b><small class="text-[10px] text-[#8e92a4]">complete</small></span>
    </div>`;
  }

  function criteriaMarkup() {
    const criteria = state.goal?.success_criteria || state.goal?.acceptance_criteria || [];
    if (!criteria.length) return '';
    return `<div class="mt-4 border-t border-white/[0.07] pt-3"><h3 class="text-[10px] font-semibold uppercase tracking-wider text-[#999bad]">Success criteria</h3><ul class="mt-2 space-y-1.5">${criteria.map((criterion) => `<li class="flex gap-2 text-xs leading-5 text-gray-300"><span class="text-cyan-300">✓</span><span>${escapeHtml(criterion)}</span></li>`).join('')}</ul></div>`;
  }

  function timelineMarkup() {
    const approved = state.goal?.status === 'approved';
    const steps = approved
      ? state.tasks
      : planSteps().map((step) => ({
        ...step,
        description: step.detail,
        acceptance_criteria: '',
        status: 'not_completed',
        preview: true,
      }));
    if (!state.goal) {
      return '<p class="mt-4 rounded-xl border border-dashed border-white/10 px-4 py-8 text-center text-xs text-[#8e92a4]">Analyze your goal to preview the milestones here.</p>';
    }
    if (!steps.length) {
      return '<p class="rounded-xl border border-dashed border-white/10 px-4 py-8 text-center text-xs text-[#8e92a4]">Your plan preview will appear here after analysis.</p>';
    }
    return `<ol class="goal-timeline mt-5 space-y-5">${steps.map((step, index) => {
      const complete = step.status === 'completed';
      return `<li class="goal-timeline-item ${step.preview ? '' : 'pb-1'} ${complete ? 'goal-confetti' : ''}">
        <span class="goal-step-badge ${complete ? '!border-emerald-300/50 !bg-emerald-400/10 !text-emerald-200' : ''}">${complete ? '✓' : escapeHtml(step.step || index + 1)}</span>
        <div class="rounded-xl border border-white/[0.07] bg-white/[0.025] p-3.5">
          <div class="flex flex-wrap items-center justify-between gap-2"><h3 class="text-sm font-medium text-white">${escapeHtml(step.title)}</h3>
            ${approved ? `<span class="rounded-full px-2 py-1 text-[10px] ${complete ? 'bg-emerald-400/10 text-emerald-200' : 'bg-red-400/[0.08] text-red-200'}">${complete ? '🟢 Completed' : '🔴 Not completed'}</span>` : ''}
          </div>
          <p class="mt-1.5 text-xs leading-5 text-[#a6a7b8]">${escapeHtml(step.description || step.detail)}</p>
          ${step.acceptance_criteria ? `<p class="mt-2 text-[11px] leading-5 text-cyan-100/80"><b class="text-cyan-200">Done means:</b> ${escapeHtml(step.acceptance_criteria)}</p>` : ''}
          ${step.time_box ? `<span class="mt-2 inline-flex rounded-full border border-amber-200/15 bg-amber-300/[0.07] px-2 py-1 text-[10px] text-amber-100">${escapeHtml(step.time_box)}</span>` : ''}
          ${!step.preview && step.due_date ? `<span class="mt-2 inline-flex rounded-full border border-cyan-200/15 bg-cyan-300/[0.06] px-2 py-1 text-[10px] text-cyan-100">Due ${escapeHtml(step.due_date)}</span>` : ''}
          ${!step.preview && step.priority ? `<span class="ml-1 mt-2 inline-flex rounded-full border border-white/10 px-2 py-1 text-[10px] text-gray-300">${escapeHtml(step.priority)} priority · ${escapeHtml(step.estimated_hours ?? 2)}h</span>` : ''}
          ${approved ? `<div class="mt-3 flex flex-wrap gap-2">${!complete ? `<button type="button" data-action="verify-task" data-task-id="${escapeHtml(step.id)}" class="rounded-lg border border-violet-300/20 bg-violet-400/[0.08] px-3 py-2 text-[11px] font-medium text-violet-100 hover:bg-violet-400/[0.14]">${isMomentum() ? 'Verify →' : 'Mark Complete'}</button>` : ''}<button type="button" data-action="delete-task" data-task-id="${escapeHtml(step.id)}" class="rounded-lg border border-rose-300/15 px-3 py-2 text-[10px] text-rose-100 hover:bg-rose-300/[0.08]">Delete task</button></div>` : ''}
        </div>
      </li>`;
    }).join('')}</ol>`;
  }

  function progressMarkup() {
    const percent = completionRatio();
    return `<div class="flex items-center justify-between gap-3">${ringMarkup(percent)}<div class="min-w-0 flex-1">
      <div class="flex items-center justify-between text-[10px] text-[#8e92a4]"><span>Milestone progress</span><span>${state.tasks.filter((task) => task.status === 'completed').length}/${state.tasks.length}</span></div>
      <div class="mt-2 h-1.5 overflow-hidden rounded-full bg-white/[0.07]"><div class="h-full rounded-full bg-gradient-to-r from-violet-500 to-cyan-300 transition-all" style="width:${percent}%"></div></div>
    </div></div>`;
  }

  function renderTaskManagementEmpty() {
    dashboard.innerHTML = `<div class="space-y-4">${switchHeader('Task Management', 'Your approved tasks and verification workflow appear here.')}
      <section class="goal-glass rounded-2xl p-6 text-center">
        <p class="text-sm font-semibold text-white">No approved task plan yet</p>
        <p class="mx-auto mt-2 max-w-md text-xs leading-5 text-[#9b9daf]">Create and approve a goal in Goal Studio first. Your tasks will then appear here without replacing the Goal Studio dashboard.</p>
        <button type="button" data-action="go-view" data-view="Goal Studio" class="mt-4 rounded-xl bg-gradient-to-r from-violet-600 to-cyan-500 px-4 py-2.5 text-xs font-semibold text-white">Open Goal Studio</button>
      </section>
    </div>`;
    bindCommonEvents();
  }

  function renderApprovedGoalStudio() {
    const momentum = isMomentum();
    const title = state.goal?.goal_title || state.goal?.sprint_goal || 'Your goal';
    const criteria = state.goal?.success_criteria || state.goal?.acceptance_criteria || [];
    const completed = state.tasks.filter((task) => task.status === 'completed').length;
    const progress = completionRatio();
    dashboard.innerHTML = `<div class="space-y-4">
      ${switchHeader('Goal Studio', momentum ? 'Your sprint brief and approved plan stay available here.' : 'Your learning goal, milestones, and progress stay together here.')}
      <section class="goal-glass rounded-2xl p-4 sm:p-6">
        <div class="flex flex-wrap items-start justify-between gap-4">
          <div class="min-w-0 flex-1">
            <p class="text-[10px] font-semibold uppercase tracking-wider ${momentum ? 'text-amber-200' : 'text-violet-200'}">${momentum ? 'Approved sprint' : 'Approved learning path'}</p>
            <h2 class="mt-1 text-xl font-semibold text-white">${escapeHtml(title)}</h2>
            <p class="mt-2 text-sm leading-6 text-[#b3b5c3]">${escapeHtml(state.goal?.description || '')}</p>
            <p class="mt-3 text-xs leading-5 text-[#9295a6]"><span class="text-gray-300">Original goal:</span> ${escapeHtml(state.goal?.details || '')}</p>
          </div>
          <div class="min-w-[155px] rounded-xl border border-white/[0.07] bg-white/[0.025] p-3">
            <div class="flex justify-between text-[10px] text-[#9699aa]"><span>Progress</span><b class="${momentum ? 'text-amber-100' : 'text-cyan-100'}">${progress}%</b></div>
            <div class="mt-2 h-1.5 overflow-hidden rounded-full bg-white/[0.08]"><div class="h-full rounded-full bg-gradient-to-r ${momentum ? 'from-amber-400 to-pink-400' : 'from-violet-500 to-cyan-300'} transition-all" style="width:${progress}%"></div></div>
            <p class="mt-1 text-[9px] text-[#797c8d]">${completed} of ${state.tasks.length} tasks verified</p>
          </div>
        </div>
        <div class="mt-4 grid gap-3 sm:grid-cols-3">
          <article class="rounded-xl border border-white/[0.07] bg-white/[0.025] p-3"><p class="text-[9px] uppercase tracking-wider text-[#9699aa]">Duration</p><p class="mt-1 text-xs text-white">${escapeHtml(state.goal?.estimated_duration || 'Not set')}</p></article>
          <article class="rounded-xl border border-white/[0.07] bg-white/[0.025] p-3"><p class="text-[9px] uppercase tracking-wider text-[#9699aa]">Target deadline</p><p class="mt-1 text-xs text-white">${escapeHtml(state.goal?.target_deadline || 'Not set')}</p></article>
          <article class="rounded-xl border border-white/[0.07] bg-white/[0.025] p-3"><p class="text-[9px] uppercase tracking-wider text-[#9699aa]">Plan status</p><p class="mt-1 text-xs text-emerald-200">Approved</p></article>
        </div>
        ${criteria.length ? `<div class="mt-4 border-t border-white/[0.07] pt-3"><h3 class="text-[10px] font-semibold uppercase tracking-wider text-[#999bad]">${momentum ? 'Sprint acceptance criteria' : 'Success criteria'}</h3><ul class="mt-2 space-y-1.5">${criteria.map((criterion) => `<li class="flex gap-2 text-xs leading-5 text-gray-300"><span class="${momentum ? 'text-amber-300' : 'text-cyan-300'}">✓</span><span>${escapeHtml(criterion)}</span></li>`).join('')}</ul></div>` : ''}
      </section>
      <section class="goal-glass rounded-2xl p-4 sm:p-5">
        <div class="mb-3 flex flex-wrap items-center justify-between gap-3"><div><p class="text-[10px] font-semibold uppercase tracking-wider ${momentum ? 'text-amber-200' : 'text-cyan-200'}">Plan overview</p><h3 class="mt-1 text-sm font-semibold text-white">${state.tasks.length} task${state.tasks.length === 1 ? '' : 's'} in this plan</h3></div><button type="button" data-action="go-view" data-view="Task Management" class="rounded-lg border border-white/10 px-3 py-2 text-[10px] text-gray-200 hover:bg-white/[0.05]">Open Task Management</button></div>
        ${!state.tasks.length ? '<p class="rounded-xl border border-dashed border-white/10 px-4 py-6 text-center text-xs text-[#8e92a4]">No tasks are attached to this goal yet.</p>' : `<ol class="divide-y divide-white/[0.07]">${state.tasks.map((task) => `<li class="flex flex-wrap items-center justify-between gap-3 py-3"><div><p class="text-xs font-medium text-white">${escapeHtml(task.step)}. ${escapeHtml(task.title)}</p><p class="mt-1 text-[10px] text-[#9295a6]">${escapeHtml(task.description)}</p></div><div class="flex items-center gap-2"><span class="text-[9px] text-cyan-100">${escapeHtml(task.due_date || 'Unscheduled')}</span><span class="rounded-full px-2 py-1 text-[9px] ${task.status === 'completed' ? 'bg-emerald-400/10 text-emerald-200' : 'bg-white/[0.05] text-gray-300'}">${task.status === 'completed' ? 'Completed' : 'Pending'}</span></div></li>`).join('')}</ol>`}
      </section>
      <div class="flex flex-wrap gap-2">
        <button type="button" data-action="go-view" data-view="Scheduling" class="rounded-xl border border-cyan-200/20 bg-cyan-300/[0.06] px-3.5 py-2.5 text-xs text-cyan-100 hover:bg-cyan-300/[0.12]">View schedule</button>
        <button type="button" data-action="new-goal" ${state.busy ? 'disabled' : ''} class="rounded-xl border border-white/10 px-3.5 py-2.5 text-xs text-gray-200 hover:bg-white/[0.05] disabled:opacity-50">＋ Create another goal</button>
        <button type="button" data-action="delete-goal" ${state.busy ? 'disabled' : ''} class="ml-auto rounded-xl border border-rose-300/20 bg-rose-300/[0.05] px-3.5 py-2.5 text-xs text-rose-100 hover:bg-rose-300/[0.1] disabled:opacity-50">Delete goal</button>
      </div>
    </div>${renderConversationUi()}${renderVerificationUi()}`;
    bindCommonEvents();
  }

  function renderPathfinder() {
    if (state.view === 'Task Management' && state.goal?.status !== 'approved') {
      renderTaskManagementEmpty();
      return;
    }
    if (state.goal?.status === 'approved' && state.view === 'Goal Studio') {
      renderApprovedGoalStudio();
      return;
    }
    if (state.goal?.status === 'approved') {
      dashboard.innerHTML = `<div id="taskScreen" class="space-y-4">
        ${switchHeader('Task Management', 'Complete each milestone and verify your understanding to track progress.')}
        <section class="goal-glass rounded-2xl p-4 sm:p-5">
          <div class="flex flex-wrap items-start justify-between gap-3"><div><p class="text-[10px] font-semibold uppercase tracking-wider text-cyan-200">Approved learning path</p><h2 class="mt-1 text-lg font-semibold text-white">${escapeHtml(state.goal.goal_title || 'Your learning path')}</h2><p class="mt-1 text-xs text-[#9295a6]">${escapeHtml(state.goal.estimated_duration || '')}</p></div>${progressMarkup()}</div>
          ${criteriaMarkup()}
          ${timelineMarkup()}
        </section>
      </div>${renderConversationUi()}${renderVerificationUi()}`;
      bindCommonEvents();
      return;
    }
    const draft = state.goal?.status !== 'approved';
    const goalTitle = state.goal?.goal_title || '';
    const details = state.goal?.details || state.detailsDraft || '';
    const isBusy = state.busy;
    dashboard.innerHTML = `${switchHeader('A path built around your goal', 'Turn a learning ambition into a sequence of testable milestones.')}
      <div class="grid gap-4 lg:grid-cols-[minmax(280px,.88fr)_minmax(380px,1.12fr)]">
        <section class="goal-glass rounded-2xl p-4 sm:p-5">
          <div class="flex items-start justify-between gap-3"><div><h2 class="text-sm font-semibold text-white">Your learning goal</h2><p class="mt-1 text-xs text-[#8e92a4]">Be specific about what you want to learn or achieve.</p></div><span class="text-xl">🧭</span></div>
          <label for="goalDetails" class="sr-only">Describe your learning goal</label>
          <textarea id="goalDetails" maxlength="10000" rows="7" placeholder="Example: Learn enough Python to build and deploy a small data dashboard..." class="mt-4 min-h-40 w-full resize-y rounded-xl border border-white/[0.09] bg-black/20 p-3.5 text-sm leading-6 text-white placeholder:text-[#686b7c] focus:border-violet-300/40 focus:outline-none">${escapeHtml(details)}</textarea>
          <div class="mt-1 flex justify-between text-[10px] text-[#777a8b]"><span>Include your current level and available time.</span><span id="goalCharCount">${details.length}/10000</span></div>
          <div class="mt-4"><p class="text-[10px] font-medium uppercase tracking-wider text-[#9194a6]">Current level</p><div class="mt-2 flex flex-wrap gap-2">
            ${[['🌱','New'],['⚡','Some experience'],['🔥','Advanced']].map(([icon, skill]) => `<button type="button" data-action="skill" data-skill="${escapeHtml(skill)}" class="goal-skill rounded-full border px-3 py-1.5 text-[11px] transition ${state.skills.has(skill) ? 'border-violet-300/40 bg-violet-300/10 text-violet-100' : 'border-white/10 text-gray-300 hover:bg-white/[0.05]'}">${icon} ${skill}</button>`).join('')}
          </div></div>
          <label class="mt-4 block text-[10px] font-medium uppercase tracking-wider text-[#9194a6]">Target deadline <span class="normal-case tracking-normal text-[#696c7c]">(optional)</span><input id="goalDeadline" type="date" value="${escapeHtml(state.deadline)}" class="mt-2 block w-full rounded-xl border border-white/[0.09] bg-black/20 px-3 py-2.5 text-xs text-gray-200 [color-scheme:dark] focus:border-violet-300/40 focus:outline-none" /></label>
          <button type="button" data-action="analyze" ${isBusy ? 'disabled' : ''} class="mt-5 flex w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-violet-600 to-cyan-500 px-4 py-3 text-xs font-semibold text-white shadow-lg shadow-violet-900/20 transition hover:brightness-110 disabled:cursor-wait disabled:opacity-60">${isBusy ? '<span class="typing-dot">●</span><span class="typing-dot">●</span><span class="typing-dot">●</span><span class="ml-1">Planning with Pathfinder…</span>' : 'Analyze with Pathfinder'}</button>
          ${!currentUser ? '<button type="button" data-action="sign-in" class="mt-3 w-full rounded-xl border border-white/10 px-3 py-2.5 text-xs text-gray-200 hover:bg-white/[0.05]">Sign in to save your goal</button>' : ''}
        </section>
        <section class="goal-glass rounded-2xl p-4 sm:p-5">
          <div class="flex flex-wrap items-start justify-between gap-3"><div><p class="text-[10px] font-semibold uppercase tracking-wider text-cyan-200">Milestone preview</p><h2 class="mt-1 text-lg font-semibold text-white">${escapeHtml(goalTitle || 'Your learning path')}</h2><p class="mt-1 text-xs text-[#9295a6]">${escapeHtml(state.goal?.estimated_duration || 'Analyze your goal to create a draft plan.')}</p></div>${state.goal?.status === 'approved' ? progressMarkup() : ''}</div>
          ${state.goal?.description ? `<p class="mt-3 text-xs leading-5 text-[#b3b5c3]">${escapeHtml(state.goal.description)}</p>` : ''}
          ${criteriaMarkup()}
          ${state.busy ? '<div class="goal-skeleton mt-5"></div><div class="goal-skeleton mt-3"></div><div class="goal-skeleton mt-3"></div>' : timelineMarkup()}
          ${state.goal?.status === 'draft' || state.goal?.status === 'needs_correction' ? `<div class="mt-5 flex flex-wrap gap-2 border-t border-white/[0.07] pt-4"><button type="button" data-action="approve" ${isBusy ? 'disabled' : ''} class="rounded-xl bg-gradient-to-r from-emerald-600 to-teal-500 px-4 py-2.5 text-xs font-semibold text-white disabled:opacity-50">✅ Approve Plan</button><button type="button" data-action="not-approve" ${isBusy ? 'disabled' : ''} class="rounded-xl border border-white/10 bg-white/[0.035] px-4 py-2.5 text-xs text-gray-200 hover:bg-white/[0.07] disabled:opacity-50">❌ Not Approve → Chat</button><button type="button" data-action="delete-goal" ${isBusy ? 'disabled' : ''} class="ml-auto rounded-xl border border-rose-300/20 px-4 py-2.5 text-xs text-rose-100 hover:bg-rose-300/[0.08] disabled:opacity-50">Delete goal</button></div>` : ''}
        </section>
      </div>${renderConversationUi()}${renderVerificationUi()}`;
    bindCommonEvents();
  }

  function taskCard(task, preview = false) {
    const completed = task.status === 'completed';
    return `<article class="goal-task-card goal-glass rounded-xl p-3.5 ${completed ? 'goal-confetti' : ''}" ${!preview && state.goal?.status === 'approved' ? `draggable="true" data-drag-task="${escapeHtml(task.id)}"` : ''}>
      <div class="flex items-start justify-between gap-2"><h4 class="text-sm font-medium leading-5 text-white">${escapeHtml(task.title)}</h4>${task.time_box ? `<span class="shrink-0 rounded-full border border-amber-200/15 bg-amber-300/[0.07] px-2 py-1 text-[9px] text-amber-100">${escapeHtml(task.time_box)}</span>` : ''}</div>
      <p class="mt-2 text-xs leading-5 text-[#a6a7b8]">${escapeHtml(task.description || task.detail)}</p>
      <p class="mt-2 text-[10px] leading-4 text-amber-100/80"><b>Done means:</b> ${escapeHtml(task.acceptance_criteria || 'Complete this sprint deliverable.')}</p>
      ${!preview ? `<div class="mt-2 flex flex-wrap gap-1.5">${task.due_date ? `<span class="rounded-full border border-cyan-200/15 bg-cyan-300/[0.06] px-2 py-1 text-[9px] text-cyan-100">Due ${escapeHtml(task.due_date)}</span>` : ''}<span class="rounded-full border border-white/10 px-2 py-1 text-[9px] text-gray-300">${escapeHtml(task.priority || 'medium')} priority · ${escapeHtml(task.estimated_hours ?? 2)}h</span></div>` : ''}
      ${preview ? '<span class="mt-3 inline-flex rounded-full border border-white/10 px-2 py-1 text-[9px] text-[#a6a7b8]">Plan preview</span>' : `<div class="mt-3 flex flex-wrap items-center justify-between gap-2"><span class="rounded-full px-2 py-1 text-[9px] ${completed ? 'bg-emerald-400/10 text-emerald-200' : 'bg-white/[0.05] text-gray-300'}">${completed ? 'Verified' : 'To do'}</span><div class="flex gap-2">${!completed ? `<button type="button" data-action="verify-task" data-task-id="${escapeHtml(task.id)}" class="rounded-lg border border-amber-200/20 bg-amber-300/[0.07] px-2.5 py-1.5 text-[10px] font-medium text-amber-100 hover:bg-amber-300/[0.12]">Verify →</button>` : ''}<button type="button" data-action="delete-task" data-task-id="${escapeHtml(task.id)}" class="rounded-lg border border-rose-300/15 px-2.5 py-1.5 text-[10px] text-rose-100 hover:bg-rose-300/[0.08]">Delete</button></div></div>`}
    </article>`;
  }

  function columnContent(column, label) {
    const draft = state.goal?.status !== 'approved';
    const loading = state.busy && draft && column === 'todo';
    const actualTasks = state.tasks.filter((task) => (task.status === 'completed' ? 'done' : task.column) === column);
    const previews = draft && column === 'todo' ? planSteps().map((step) => ({
      ...step,
      description: step.detail,
      acceptance_criteria: step.detail,
      preview: true,
    })) : [];
    const cards = draft ? previews : actualTasks;
    return `<section class="goal-kanban-column goal-column-drop goal-glass rounded-2xl p-3.5 transition-colors" data-column="${column}">
      <header class="mb-3 flex items-center justify-between"><div class="flex items-center gap-2"><h3 class="text-xs font-semibold text-white">${label}</h3><span class="rounded-full bg-white/[0.06] px-2 py-0.5 text-[9px] text-gray-300">${cards.length}</span></div><span class="h-2 w-2 rounded-full ${column === 'done' ? 'bg-emerald-300' : column === 'doing' ? 'bg-pink-300' : 'bg-amber-300'}"></span></header>
      <div class="space-y-2.5">${loading ? '<div class="goal-skeleton"></div><div class="goal-skeleton"></div>' : (cards.length ? cards.map((task) => taskCard(task, Boolean(task.preview))).join('') : '<p class="rounded-xl border border-dashed border-white/[0.08] px-3 py-6 text-center text-[10px] text-[#777a8b]">No tasks in this column.</p>')}</div>
    </section>`;
  }

  function renderMomentum() {
    if (state.view === 'Task Management' && state.goal?.status !== 'approved') {
      renderTaskManagementEmpty();
      return;
    }
    if (state.goal?.status === 'approved' && state.view === 'Goal Studio') {
      renderApprovedGoalStudio();
      return;
    }
    const draft = state.goal?.status !== 'approved';
    const goalText = state.goal?.sprint_goal || '';
    const progress = completionRatio();
    dashboard.innerHTML = `${switchHeader(
      draft ? 'Make this sprint shippable' : 'Sprint Task Management',
      draft ? 'A focused MVP, visible deliverables, and clear done criteria.' : 'Move tasks across the board and verify completed work.',
    )}
      ${state.goal ? `<section class="goal-glass mb-4 rounded-2xl p-4 sm:p-5">
        <div class="flex flex-wrap items-start justify-between gap-3"><div class="min-w-0 flex-1"><p class="text-[10px] font-semibold uppercase tracking-wider text-amber-200">Sprint goal</p><h2 class="mt-1 text-lg font-semibold text-white">${escapeHtml(goalText || 'Sprint brief')}</h2><p class="mt-1 max-w-3xl text-xs leading-5 text-[#a6a7b8]">${escapeHtml(state.goal.description || '')}</p></div><div class="min-w-[155px] rounded-xl border border-white/[0.07] bg-white/[0.025] p-3"><div class="flex justify-between text-[10px] text-[#9699aa]"><span>Progress</span><b class="text-amber-100">${progress}%</b></div><div class="mt-2 h-1.5 overflow-hidden rounded-full bg-white/[0.08]"><div class="h-full rounded-full bg-gradient-to-r from-amber-400 to-pink-400 transition-all" style="width:${progress}%"></div></div><p class="mt-1 text-[9px] text-[#797c8d]">${state.tasks.filter((task) => task.status === 'completed').length} / ${state.tasks.length} verified</p></div></div>
        ${criteriaMarkup()}
      </section>` : `<section class="goal-glass mb-4 rounded-2xl p-4 sm:p-5"><p class="text-[10px] font-semibold uppercase tracking-wider text-amber-200">Sprint brief</p><p class="mt-1 text-xs text-[#8e92a4]">Describe the outcome you want to ship this week.</p></section>`}
      ${draft ? `<section class="goal-glass mb-4 rounded-2xl p-4 sm:p-5"><label for="goalDetails" class="block text-sm font-semibold text-white">What do you want to ship?</label><textarea id="goalDetails" maxlength="10000" rows="3" placeholder="Example: Publish a simple portfolio with three project case studies..." class="mt-3 min-h-24 w-full resize-y rounded-xl border border-white/[0.09] bg-black/20 p-3.5 text-sm leading-6 text-white placeholder:text-[#686b7c] focus:border-amber-300/40 focus:outline-none">${escapeHtml(state.goal?.details || state.detailsDraft || '')}</textarea><div class="mt-1 text-right text-[10px] text-[#777a8b]"><span id="goalCharCount">${(state.goal?.details || state.detailsDraft || '').length}/10000</span></div>
        <label class="mt-3 block text-[10px] font-medium uppercase tracking-wider text-[#9194a6]">Target deadline <span class="normal-case tracking-normal text-[#696c7c]">(optional)</span><input id="goalDeadline" type="date" value="${escapeHtml(state.deadline)}" class="mt-2 block w-full rounded-xl border border-white/[0.09] bg-black/20 px-3 py-2.5 text-xs text-gray-200 [color-scheme:dark] focus:border-amber-300/40 focus:outline-none" /></label>
        <button type="button" data-action="analyze" ${state.busy ? 'disabled' : ''} class="mt-3 rounded-xl bg-gradient-to-r from-amber-500 to-pink-500 px-4 py-3 text-xs font-semibold text-white shadow-lg shadow-amber-900/20 hover:brightness-110 disabled:opacity-60">${state.busy ? '⏳ Scoping sprint…' : 'Analyze with Momentum'}</button>
        ${!currentUser ? '<button type="button" data-action="sign-in" class="ml-2 rounded-xl border border-white/10 px-3.5 py-3 text-xs text-gray-200 hover:bg-white/[0.05]">Sign in to save</button>' : ''}
      </section>` : ''}
      <div id="${draft ? 'goalScreen' : 'taskScreen'}" class="goal-kanban">${columnContent('todo', 'To Do')}${columnContent('doing', 'Doing')}${columnContent('done', 'Done')}</div>
      <div class="mt-4 flex flex-wrap gap-2">
        ${draft && state.goal ? `<button type="button" data-action="approve" ${state.busy ? 'disabled' : ''} class="rounded-xl bg-gradient-to-r from-emerald-600 to-teal-500 px-4 py-2.5 text-xs font-semibold text-white disabled:opacity-50">${state.busy ? 'Approving sprint…' : '✅ Approve Sprint'}</button><button type="button" data-action="not-approve" ${state.busy ? 'disabled' : ''} class="rounded-xl border border-white/10 bg-white/[0.035] px-4 py-2.5 text-xs text-gray-200 hover:bg-white/[0.07] disabled:opacity-50">❌ Rescope → Chat</button><button type="button" data-action="delete-goal" ${state.busy ? 'disabled' : ''} class="ml-auto rounded-xl border border-rose-300/20 px-4 py-2.5 text-xs text-rose-100 hover:bg-rose-300/[0.08] disabled:opacity-50">Delete goal</button>` : ''}
        ${!draft ? '<button type="button" data-action="toggle-add-task" class="rounded-xl border border-amber-200/20 bg-amber-300/[0.07] px-4 py-2.5 text-xs font-medium text-amber-100 hover:bg-amber-300/[0.12]">＋ Add task</button>' : ''}
      </div>
      ${!draft ? renderAddTaskForm() : ''}
      ${renderConversationUi()}${renderVerificationUi()}`;
    bindCommonEvents();
    bindDragEvents();
  }

  function renderConversationUi() {
    if (!state.chatOpen) return '';
    const momentum = isMomentum();
    return `<div class="goal-chat-backdrop" data-action="close-chat"></div>
      <aside class="goal-chat-drawer ${momentum ? 'goal-rescope-popover' : ''} rounded-l-2xl" aria-label="${momentum ? 'Rescope sprint' : 'Plan correction chat'}">
        <header class="flex items-center justify-between border-b border-white/[0.08] p-4"><div><p class="text-[10px] font-semibold uppercase tracking-wider ${momentum ? 'text-amber-200' : 'text-violet-200'}">${momentum ? 'Rescope sprint' : 'Pathfinder chat'}</p><h3 class="mt-1 text-sm font-semibold text-white">Tune this plan</h3></div><button type="button" data-action="close-chat" class="rounded-lg p-2 text-gray-400 hover:bg-white/[0.07] hover:text-white" aria-label="Close chat">✕</button></header>
        <div id="goalChatMessages" class="flex-1 space-y-3 overflow-y-auto p-4">${state.chat.map((message, index) => `<div class="max-w-[90%] rounded-2xl ${message.role === 'user' ? 'ml-auto bg-violet-500/20 text-violet-50' : 'mr-auto bg-white/[0.06] text-gray-200'} px-3.5 py-3 text-xs leading-5">${escapeHtml(message.message)}${message.what_changed ? `<div class="mt-3 rounded-xl border border-emerald-300/20 bg-emerald-300/[0.06] p-3"><b class="text-emerald-200">Plan updated</b><p class="mt-1 text-[10px] text-gray-300">${escapeHtml(message.what_changed)}</p></div>` : ''}${message.error ? `<div class="mt-3 rounded-xl border border-rose-300/20 bg-rose-300/[0.06] p-3 text-[10px] leading-5 text-rose-100"><p>BearX could not update the plan: ${escapeHtml(message.error)}</p><button type="button" data-action="retry-chat" data-chat-index="${index}" class="mt-2 rounded-lg border border-rose-200/20 px-2.5 py-1.5 font-medium text-rose-50 hover:bg-rose-200/[0.08]">Retry this message</button></div>` : ''}</div>`).join('')}</div>
        ${state.busy ? '<div class="mx-4 mb-2 flex gap-1"><span class="typing-dot">●</span><span class="typing-dot">●</span><span class="typing-dot">●</span></div>' : ''}
        <form id="goalChatForm" class="border-t border-white/[0.08] p-3"><label for="goalChatInput" class="sr-only">Message BearX about your plan</label><div class="flex items-end gap-2"><textarea id="goalChatInput" rows="2" maxlength="4000" placeholder="What should change?" class="max-h-32 min-h-11 flex-1 resize-y rounded-xl border border-white/10 bg-black/20 px-3 py-2.5 text-xs text-white placeholder:text-[#727587] focus:border-violet-300/40 focus:outline-none">${escapeHtml(state.chatDraft)}</textarea><button type="submit" ${state.busy ? 'disabled' : ''} class="rounded-xl bg-gradient-to-r ${momentum ? 'from-amber-500 to-pink-500' : 'from-violet-600 to-cyan-500'} px-3.5 py-3 text-xs font-semibold text-white disabled:opacity-50">Send</button></div></form>
      </aside>`;
  }

  function renderVerificationUi() {
    if (!state.activeTask) return '';
    const momentum = isMomentum();
    const questions = state.questions || [];
    const task = state.activeTask;
    const feedback = state.verificationFeedback;
    return `<div class="goal-verification-modal" role="dialog" aria-modal="true" aria-labelledby="verificationHeading">
      <section class="goal-glass ${feedback && !feedback.passed ? 'goal-shake' : ''} my-auto w-full max-w-2xl rounded-2xl p-4 sm:p-6">
        <header class="flex items-start justify-between gap-3"><div><p class="text-[10px] font-semibold uppercase tracking-wider ${momentum ? 'text-amber-200' : 'text-violet-200'}">${momentum ? 'Show your work' : 'Socratic check'}</p><h2 id="verificationHeading" class="mt-1 text-lg font-semibold text-white">${escapeHtml(task.title)}</h2><p class="mt-1 text-xs text-[#9699aa]">${momentum ? 'Share the artifact and reflect on what you learned.' : 'Answer each question in your own words.'}</p></div><button type="button" data-action="close-verification" class="rounded-lg p-2 text-gray-400 hover:bg-white/[0.07]" aria-label="Close verification">✕</button></header>
        ${state.busy && !questions.length ? '<div class="goal-skeleton mt-4"></div><div class="goal-skeleton mt-3"></div>' : (momentum ? `<label class="mt-4 block text-xs text-gray-300">Artifact link or shipped work<textarea id="verificationAnswer0" rows="2" maxlength="2000" placeholder="Paste a link or briefly describe what you shipped" class="mt-2 block w-full resize-y rounded-xl border border-white/10 bg-black/20 p-3 text-xs leading-5 text-white placeholder:text-[#727587] focus:border-amber-300/40 focus:outline-none">${escapeHtml(state.answerValues?.[0] || '')}</textarea><span class="mt-1 block text-right text-[10px] text-[#777a8b]"><span data-char-for="verificationAnswer0">${(state.answerValues?.[0] || '').length}</span>/2000</span></label>
          <label class="mt-4 block text-xs text-gray-300">Reflection · what worked, what didn't<textarea id="verificationAnswer1" rows="3" maxlength="2000" placeholder="Write two short lines: what worked, and what didn't." class="mt-2 block w-full resize-y rounded-xl border border-white/10 bg-black/20 p-3 text-xs leading-5 text-white placeholder:text-[#727587] focus:border-amber-300/40 focus:outline-none">${escapeHtml(state.answerValues?.[1] || '')}</textarea><span class="mt-1 block text-right text-[10px] text-[#777a8b]"><span data-char-for="verificationAnswer1">${(state.answerValues?.[1] || '').length}</span>/2000</span></label>
          <label class="mt-3 block text-[10px] text-[#9b9daf]">Artifact URL (optional)<input id="verificationArtifact" type="url" maxlength="2000" value="${escapeHtml(state.artifact || '')}" placeholder="https://…" class="mt-1.5 block w-full rounded-xl border border-white/10 bg-black/20 px-3 py-2.5 text-xs text-white focus:border-amber-300/40 focus:outline-none" /></label>`
          : `<div class="mt-4 space-y-3">${questions.map((question, index) => `<label class="block rounded-xl border border-white/[0.07] bg-white/[0.025] p-3.5 text-xs text-gray-200"><span class="font-medium text-violet-100">${index + 1}. ${escapeHtml(question)}</span><textarea id="verificationAnswer${index}" rows="2" maxlength="2000" class="mt-2 block w-full min-h-16 resize-y rounded-lg border border-white/10 bg-black/20 p-2.5 text-xs leading-5 text-white focus:border-violet-300/40 focus:outline-none" placeholder="Explain your answer…">${escapeHtml(state.answerValues?.[index] || '')}</textarea><span class="mt-1 block text-right text-[10px] text-[#777a8b]"><span data-char-for="verificationAnswer${index}">${(state.answerValues?.[index] || '').length}</span>/2000</span>${feedback?.feedback?.[index] ? `<span class="mt-2 block text-[11px] leading-5 ${feedback.passed ? 'text-emerald-200' : 'text-amber-100'}">BearX: ${escapeHtml(feedback.feedback[index])}</span>` : ''}</label>`).join('')}</div>`)}
        ${feedback ? `<div class="mt-4 rounded-xl border ${feedback.passed ? 'border-emerald-300/20 bg-emerald-300/[0.07]' : 'border-amber-300/20 bg-amber-300/[0.06]'} p-3"><p class="text-xs font-medium ${feedback.passed ? 'text-emerald-100' : 'text-amber-100'}">${feedback.passed ? '✅ Passed' : '↻ Not quite — revise and retry'} · ${Math.round(feedback.score * 100)}%</p><p class="mt-1 text-xs leading-5 text-gray-300">${escapeHtml(feedback.summary)}</p></div>` : ''}
        <div class="mt-5 flex flex-wrap justify-end gap-2"><button type="button" data-action="close-verification" class="rounded-xl border border-white/10 px-4 py-2.5 text-xs text-gray-300 hover:bg-white/[0.05]">Cancel</button><button type="button" data-action="submit-verification" ${state.busy ? 'disabled' : ''} class="rounded-xl bg-gradient-to-r ${momentum ? 'from-amber-500 to-pink-500' : 'from-violet-600 to-cyan-500'} px-4 py-2.5 text-xs font-semibold text-white disabled:opacity-50">${state.busy ? 'Reviewing…' : feedback ? 'Retry review' : 'Submit for review'}</button></div>
      </section>
    </div>`;
  }

  function renderAddTaskForm() {
    return `<form id="goalAddTaskForm" class="${state.addTaskOpen ? '' : 'hidden'} goal-glass mt-3 grid gap-2 rounded-2xl p-4 sm:grid-cols-2">
      <label class="text-[10px] text-gray-300">Task title<input name="title" required maxlength="160" class="mt-1 block w-full rounded-lg border border-white/10 bg-black/20 px-3 py-2 text-xs text-white focus:outline-none" /></label>
      <label class="text-[10px] text-gray-300">Time box<input name="time_box" required maxlength="80" placeholder="e.g. 2 hours" class="mt-1 block w-full rounded-lg border border-white/10 bg-black/20 px-3 py-2 text-xs text-white focus:outline-none" /></label>
      <label class="text-[10px] text-gray-300">Priority<select name="priority" class="mt-1 block w-full rounded-lg border border-white/10 bg-[#151720] px-3 py-2 text-xs text-white"><option value="low">Low</option><option value="medium" selected>Medium</option><option value="high">High</option></select></label>
      <label class="text-[10px] text-gray-300">Estimated effort (hours)<input name="estimated_hours" type="number" min="0.25" max="24" step="0.25" value="2" required class="mt-1 block w-full rounded-lg border border-white/10 bg-black/20 px-3 py-2 text-xs text-white focus:outline-none" /></label>
      <label class="text-[10px] text-gray-300 sm:col-span-2">Description<textarea name="description" required maxlength="2000" rows="2" class="mt-1 block w-full rounded-lg border border-white/10 bg-black/20 px-3 py-2 text-xs text-white focus:outline-none"></textarea></label>
      <label class="text-[10px] text-gray-300 sm:col-span-2">Done means<textarea name="acceptance_criteria" required maxlength="1000" rows="2" class="mt-1 block w-full rounded-lg border border-white/10 bg-black/20 px-3 py-2 text-xs text-white focus:outline-none"></textarea></label>
      <div class="flex gap-2 sm:col-span-2"><button class="rounded-lg bg-amber-400/15 px-3 py-2 text-xs font-medium text-amber-100 hover:bg-amber-400/20" type="submit">Save task</button><button class="rounded-lg border border-white/10 px-3 py-2 text-xs text-gray-300" data-action="toggle-add-task" type="button">Cancel</button></div>
    </form>`;
  }

  function dashboardTaskList() {
    if (!state.goal) {
      return '<p class="rounded-xl border border-dashed border-white/10 px-4 py-8 text-center text-xs text-[#8e92a4]">Choose an agent and approve a goal to see scheduled tasks.</p>';
    }
    if (!state.tasks.length) {
      return '<p class="rounded-xl border border-dashed border-white/10 px-4 py-8 text-center text-xs text-[#8e92a4]">Approve this plan to create scheduled tasks.</p>';
    }
    return `<ol class="divide-y divide-white/[0.07]">${state.tasks.map((task) => `<li class="flex flex-wrap items-center justify-between gap-3 py-3">
      <div class="min-w-0"><p class="text-sm font-medium text-white">${escapeHtml(task.title)}</p><p class="mt-1 text-[11px] text-[#9295a6]">${escapeHtml(task.description)}</p></div>
      <div class="flex items-center gap-3"><span class="rounded-full border border-cyan-200/15 bg-cyan-300/[0.06] px-2.5 py-1 text-[10px] text-cyan-100">${escapeHtml(task.due_date || 'Unscheduled')}</span><span class="text-[10px] ${task.status === 'completed' ? 'text-emerald-200' : 'text-[#a6a7b8]'}">${task.status === 'completed' ? 'Completed' : task.column === 'doing' ? 'Doing' : 'To do'}</span></div>
    </li>`).join('')}</ol>`;
  }

  function schedulePreferences() {
    return state.schedule?.schedule_preferences || state.goal?.schedule_preferences || {
      hours_per_day: 3,
      work_days: [0, 1, 2, 3, 4],
      unavailable_dates: [],
    };
  }

  function renderScheduleTaskList() {
    if (!state.goal || state.goal.status !== 'approved' || !state.tasks.length) {
      return '<p class="rounded-xl border border-dashed border-white/10 px-4 py-8 text-center text-xs text-[#8e92a4]">Approve a goal plan to create and schedule tasks.</p>';
    }
    return `<div class="space-y-3">${state.tasks.map((task) => `<article class="rounded-xl border border-white/[0.07] bg-white/[0.025] p-3.5">
      <div class="flex flex-wrap items-start justify-between gap-2"><div><p class="text-sm font-medium text-white">${escapeHtml(task.title)}</p><p class="mt-1 text-[11px] leading-5 text-[#9295a6]">${escapeHtml(task.description)}</p><p class="mt-1 text-[10px] text-cyan-100/80">Done means: ${escapeHtml(task.acceptance_criteria)}</p></div><span class="rounded-full px-2 py-1 text-[9px] ${task.status === 'completed' ? 'bg-emerald-400/10 text-emerald-200' : 'bg-white/[0.05] text-gray-300'}">${task.status === 'completed' ? 'Completed' : task.column === 'doing' ? 'Doing' : 'To do'}</span></div>
      <div class="mt-3 grid gap-2 sm:grid-cols-[1fr_1fr_1fr_auto] sm:items-end">
        <label class="text-[9px] text-[#9b9daf]">Due date<input id="schedule-date-${escapeHtml(task.id)}" type="date" value="${escapeHtml(task.due_date || '')}" ${task.status === 'completed' || state.busy ? 'disabled' : ''} class="mt-1 block w-full rounded-lg border border-white/10 bg-black/20 px-2.5 py-2 text-[10px] text-white [color-scheme:dark] disabled:opacity-50" /></label>
        <label class="text-[9px] text-[#9b9daf]">Priority<select id="schedule-priority-${escapeHtml(task.id)}" ${task.status === 'completed' || state.busy ? 'disabled' : ''} class="mt-1 block w-full rounded-lg border border-white/10 bg-[#151720] px-2.5 py-2 text-[10px] text-white disabled:opacity-50">${['low', 'medium', 'high'].map((priority) => `<option value="${priority}" ${task.priority === priority ? 'selected' : ''}>${priority[0].toUpperCase()}${priority.slice(1)}</option>`).join('')}</select></label>
        <label class="text-[9px] text-[#9b9daf]">Effort hours<input id="schedule-hours-${escapeHtml(task.id)}" type="number" min="0.25" max="24" step="0.25" value="${escapeHtml(task.estimated_hours ?? 2)}" ${task.status === 'completed' || state.busy ? 'disabled' : ''} class="mt-1 block w-full rounded-lg border border-white/10 bg-black/20 px-2.5 py-2 text-[10px] text-white disabled:opacity-50" /></label>
        <button type="button" data-action="save-task-schedule" data-task-id="${escapeHtml(task.id)}" ${task.status === 'completed' || state.busy ? 'disabled' : ''} class="rounded-lg border border-cyan-200/20 bg-cyan-300/[0.06] px-3 py-2 text-[10px] font-medium text-cyan-100 hover:bg-cyan-300/[0.12] disabled:opacity-50">Save</button>
      </div>
    </article>`).join('')}</div>`;
  }

  function renderSchedulingDashboard() {
    const preferences = schedulePreferences();
    const workDays = new Set(preferences.work_days || []);
    const weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
    const pending = state.tasks.filter((task) => task.status !== 'completed');
    const deadline = state.schedule?.target_deadline || state.goal?.target_deadline;
    const deadlineConflict = deadline && pending.some((task) => task.due_date && task.due_date > deadline);
    return `<section class="goal-glass rounded-2xl p-4 sm:p-5">
      <div class="mb-4 flex flex-wrap items-start justify-between gap-3"><div><p class="text-[10px] font-semibold uppercase tracking-wider text-cyan-200">Smart schedule</p><h2 class="mt-1 text-lg font-semibold text-white">${escapeHtml(state.goal?.goal_title || state.goal?.sprint_goal || 'Your schedule')}</h2><p class="mt-1 text-xs text-[#9699aa]">Target deadline: ${escapeHtml(deadline || 'Not set')}</p></div><div class="flex gap-2"><button type="button" data-action="refresh-dashboard" ${state.busy ? 'disabled' : ''} class="rounded-lg border border-white/10 px-3 py-2 text-[10px] text-gray-200 hover:bg-white/[0.05] disabled:opacity-50">Refresh schedule</button>${state.goal?.status === 'approved' ? `<button type="button" data-action="delete-schedule" ${state.busy ? 'disabled' : ''} class="rounded-lg border border-rose-300/20 px-3 py-2 text-[10px] text-rose-100 hover:bg-rose-300/[0.08] disabled:opacity-50">Clear schedule</button>` : ''}</div></div>
      ${deadlineConflict ? '<p class="mb-3 rounded-xl border border-amber-300/20 bg-amber-300/[0.06] p-3 text-xs leading-5 text-amber-100">Some pending tasks currently fall after your target deadline. Increase daily capacity, add workdays, or adjust the deadline.</p>' : ''}
      <form id="goalScheduleForm" class="mb-4 rounded-xl border border-white/[0.07] bg-white/[0.025] p-3.5">
        <div class="grid gap-3 sm:grid-cols-2">
          <label class="text-[10px] text-[#a6a7b8]">Available focus hours per workday<input name="hours_per_day" type="number" min="0.25" max="24" step="0.25" value="${escapeHtml(preferences.hours_per_day ?? 3)}" required ${state.busy || !state.goal || state.goal.status !== 'approved' ? 'disabled' : ''} class="mt-1.5 block w-full rounded-lg border border-white/10 bg-black/20 px-3 py-2.5 text-xs text-white disabled:opacity-50" /></label>
          <label class="text-[10px] text-[#a6a7b8]">Unavailable dates <span class="text-[#777a8b]">(comma-separated YYYY-MM-DD)</span><input name="unavailable_dates" value="${escapeHtml((preferences.unavailable_dates || []).join(', '))}" placeholder="2026-06-15, 2026-06-19" ${state.busy || !state.goal || state.goal.status !== 'approved' ? 'disabled' : ''} class="mt-1.5 block w-full rounded-lg border border-white/10 bg-black/20 px-3 py-2.5 text-xs text-white placeholder:text-[#686b7c] disabled:opacity-50" /></label>
        </div>
        <fieldset class="mt-3"><legend class="text-[10px] text-[#a6a7b8]">Working days</legend><div class="mt-2 flex flex-wrap gap-2">${weekdays.map((day, index) => `<label class="flex cursor-pointer items-center gap-1.5 rounded-lg border border-white/10 px-2.5 py-1.5 text-[10px] text-gray-300"><input type="checkbox" name="work_days" value="${index}" ${workDays.has(index) ? 'checked' : ''} ${state.busy || !state.goal || state.goal.status !== 'approved' ? 'disabled' : ''} class="accent-cyan-400" />${day}</label>`).join('')}</div></fieldset>
        <button type="submit" ${state.busy || !state.goal || state.goal.status !== 'approved' ? 'disabled' : ''} class="mt-3 rounded-lg bg-gradient-to-r from-cyan-600 to-violet-500 px-3.5 py-2.5 text-[10px] font-semibold text-white disabled:opacity-50">${state.busy ? 'Scheduling…' : 'Apply preferences & auto-schedule'}</button>
        ${state.goal?.status !== 'approved' ? '<p class="mt-2 text-[10px] text-[#8e92a4]">Approve a plan first; you can then auto-schedule and edit individual task dates.</p>' : ''}
      </form>
      ${renderScheduleTaskList()}
    </section>`;
  }

  function renderReschedulingDashboard() {
    const approved = state.goal?.status === 'approved';
    const lastReschedule = state.lastReschedule;
    return `<div class="grid gap-4 lg:grid-cols-[minmax(260px,.75fr)_minmax(360px,1.25fr)]">
      <section class="goal-glass rounded-2xl p-4 sm:p-5">
        <p class="text-[10px] font-semibold uppercase tracking-wider text-amber-200">Adapt your plan</p><h2 class="mt-1 text-lg font-semibold text-white">What changed?</h2>
        <p class="mt-2 text-xs leading-5 text-[#a6a7b8]">Tell BearX what you missed or how much time you have. It will revise the schedule for incomplete tasks while keeping verified work untouched.</p>
        <p class="mt-2 text-[10px] leading-5 text-[#85899a]">Rescheduling honors your saved daily focus hours, working days, and unavailable dates from Smart Scheduling.</p>
        <form id="goalRescheduleForm" class="mt-4">
          <label for="rescheduleMessage" class="sr-only">Describe your scheduling change</label>
          <textarea id="rescheduleMessage" rows="5" maxlength="4000" required placeholder="I missed yesterday's tasks, and I only have one hour today…" class="w-full resize-y rounded-xl border border-white/[0.09] bg-black/20 p-3.5 text-sm leading-6 text-white placeholder:text-[#686b7c] focus:border-amber-300/40 focus:outline-none">${escapeHtml(state.rescheduleMessage || '')}</textarea>
          <button type="submit" ${state.busy || !approved ? 'disabled' : ''} class="mt-3 w-full rounded-xl bg-gradient-to-r from-amber-500 to-pink-500 px-4 py-3 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50">${state.busy ? 'BearX is reshaping your schedule…' : 'Reschedule with BearX'}</button>
          ${!approved ? '<p class="mt-2 text-[10px] text-[#8e92a4]">Approve a goal plan before asking BearX to reschedule tasks.</p>' : ''}
        </form>
        ${lastReschedule ? `<div class="mt-4 rounded-xl border border-emerald-300/20 bg-emerald-300/[0.06] p-3"><p class="text-xs font-medium text-emerald-100">Schedule updated</p><p class="mt-1 text-[11px] leading-5 text-gray-300">${escapeHtml(lastReschedule.what_changed || lastReschedule.assistant_reply)}</p></div>` : ''}
      </section>
      <section class="goal-glass rounded-2xl p-4 sm:p-5"><div class="mb-3"><p class="text-[10px] font-semibold uppercase tracking-wider text-cyan-200">Current schedule</p><h3 class="mt-1 text-sm font-semibold text-white">Incomplete tasks move; completed tasks stay put.</h3></div>${dashboardTaskList()}</section>
    </div>`;
  }

  function renderAnalyticsDashboard() {
    const metrics = state.analytics;
    if (!state.goal) {
      return '<section class="goal-glass rounded-2xl p-6 text-center text-sm text-[#9b9daf]">Select an agent and analyze a goal to see your progress analytics.</section>';
    }
    const percent = metrics?.completion_percent || 0;
    return `<section class="goal-glass rounded-2xl p-4 sm:p-6">
      <div class="flex flex-wrap items-start justify-between gap-4"><div><p class="text-[10px] font-semibold uppercase tracking-wider text-violet-200">Progress analytics</p><h2 class="mt-1 text-lg font-semibold text-white">${escapeHtml(metrics?.goal_title || state.goal.goal_title || state.goal.sprint_goal || 'Goal progress')}</h2><p class="mt-1 text-xs text-[#9295a6]">Updates after each successful task verification.</p></div>${ringMarkup(percent)}</div>
      <div class="mt-5 grid gap-3 sm:grid-cols-3">
        <article class="rounded-xl border border-white/[0.07] bg-white/[0.025] p-4"><p class="text-[10px] uppercase tracking-wider text-[#9699aa]">Completed</p><p class="mt-2 text-2xl font-semibold text-emerald-200">${metrics?.completed_tasks ?? 0}</p><p class="mt-1 text-[10px] text-[#85899a]">Verified tasks</p></article>
        <article class="rounded-xl border border-white/[0.07] bg-white/[0.025] p-4"><p class="text-[10px] uppercase tracking-wider text-[#9699aa]">Pending</p><p class="mt-2 text-2xl font-semibold text-amber-100">${metrics?.pending_tasks ?? 0}</p><p class="mt-1 text-[10px] text-[#85899a]">Tasks remaining</p></article>
        <article class="rounded-xl border border-white/[0.07] bg-white/[0.025] p-4"><p class="text-[10px] uppercase tracking-wider text-[#9699aa]">Streak</p><p class="mt-2 text-2xl font-semibold text-cyan-100">${metrics?.streak_days ?? 0}</p><p class="mt-1 text-[10px] text-[#85899a]">Consecutive active days</p></article>
      </div>
      <div class="mt-5"><div class="flex justify-between text-[10px] text-[#9699aa]"><span>Overall completion</span><span>${percent}%</span></div><div class="mt-2 h-2 overflow-hidden rounded-full bg-white/[0.08]"><div class="h-full rounded-full bg-gradient-to-r from-violet-500 to-cyan-300 transition-all duration-500" style="width:${percent}%"></div></div></div>
    </section>`;
  }

  function renderNotificationsDashboard() {
    const items = state.notifications || [];
    return `<section class="goal-glass rounded-2xl p-4 sm:p-5">
      <div class="mb-4 flex items-center justify-between gap-3"><div><p class="text-[10px] font-semibold uppercase tracking-wider text-pink-200">Notification center</p><h2 class="mt-1 text-lg font-semibold text-white">Deadlines &amp; schedule updates</h2></div><span class="rounded-full border border-white/10 px-2.5 py-1 text-[10px] text-gray-300">${items.length} notice${items.length === 1 ? '' : 's'}</span></div>
      ${!state.goal ? '<p class="rounded-xl border border-dashed border-white/10 px-4 py-8 text-center text-xs text-[#8e92a4]">Select an agent and create a goal to receive reminders.</p>' : !items.length ? '<p class="rounded-xl border border-dashed border-white/10 px-4 py-8 text-center text-xs text-[#8e92a4]">No active notifications. Dismissed alerts are hidden.</p>' : `<div class="space-y-3">${items.map((item) => `<article class="rounded-xl border border-white/[0.08] bg-white/[0.025] p-4"><div class="flex flex-wrap items-start justify-between gap-3"><div><span class="rounded-full px-2 py-1 text-[9px] ${item.category === 'deadline' ? 'bg-pink-400/10 text-pink-100' : item.category === 'schedule_conflict' ? 'bg-amber-400/10 text-amber-100' : 'bg-cyan-400/10 text-cyan-100'}">${escapeHtml(item.category)}</span><h3 class="mt-2 text-sm font-medium text-white">${escapeHtml(item.title)}</h3><p class="mt-1 text-xs leading-5 text-[#a6a7b8]">${escapeHtml(item.message)}</p><p class="mt-2 text-[9px] text-[#777a8b]">${escapeHtml(item.created_at)}</p>${item.snoozed_until ? `<p class="mt-1 text-[10px] text-amber-100">Reminder delayed until ${escapeHtml(item.snoozed_until)}</p>` : ''}</div><div class="flex shrink-0 gap-2">${!item.snoozed_until ? `<button type="button" data-action="remind-later" data-notification-id="${escapeHtml(item.id)}" ${state.busy ? 'disabled' : ''} class="rounded-lg border border-pink-200/15 bg-pink-300/[0.06] px-3 py-2 text-[10px] text-pink-100 hover:bg-pink-300/[0.12] disabled:opacity-50">Remind me later</button>` : ''}<button type="button" data-action="dismiss-notification" data-notification-id="${escapeHtml(item.id)}" ${state.busy ? 'disabled' : ''} class="rounded-lg border border-white/10 px-3 py-2 text-[10px] text-gray-200 hover:bg-white/[0.06] disabled:opacity-50">Dismiss</button></div></div></article>`).join('')}</div>`}
    </section>`;
  }

  function renderExtraDashboard() {
    const title = state.view;
    const subtitle = {
      Scheduling: 'A clear timeline of upcoming tasks and deadlines.',
      'AI Rescheduling': 'Tell BearX what changed and keep your progress.',
      Analytics: 'See verified progress, pending work, and your streak.',
      Notifications: 'Review deadline reminders and schedule changes.',
    }[state.view] || '';
    const body = state.view === 'Scheduling'
      ? renderSchedulingDashboard()
      : state.view === 'AI Rescheduling'
        ? renderReschedulingDashboard()
        : state.view === 'Analytics'
          ? renderAnalyticsDashboard()
          : renderNotificationsDashboard();
    return `${switchHeader(title, subtitle)}${body}${renderConversationUi()}${renderVerificationUi()}`;
  }

  function render() {
    if (!state.agent) {
      renderPicker();
      return;
    }
    selector.classList.add('hidden');
    dashboard.classList.remove('hidden');
    if (['Scheduling', 'AI Rescheduling', 'Analytics', 'Notifications'].includes(state.view)) {
      dashboard.innerHTML = renderExtraDashboard();
      bindCommonEvents();
      return;
    }
    if (isMomentum()) renderMomentum();
    else renderPathfinder();
  }

  async function analyze() {
    const detailsInput = dashboard.querySelector('#goalDetails');
    const details = detailsInput?.value.trim();
    if (!details || details.length < 8) {
      showToast('Describe your goal in at least 8 characters.');
      detailsInput?.focus();
      return;
    }
    if (!currentUser) return requireSignIn();
    state.detailsDraft = details;
    state.deadline = dashboard.querySelector('#goalDeadline')?.value || '';
    const constraints = [];
    if (!isMomentum() && state.skills.size) constraints.push(`Current level: ${Array.from(state.skills).join(', ')}.`);
    const deadline = dashboard.querySelector('#goalDeadline')?.value;
    if (deadline) constraints.push(`Target deadline: ${deadline}.`);
    state.busy = true;
    state.goal = null;
    state.tasks = [];
    render();
    try {
      state.goal = await request('/api/goal/analyze', {
        method: 'POST',
        body: {
          agent: state.agent,
          details,
          constraints: constraints.join('\n'),
          target_deadline: state.deadline || null,
        },
      });
      state.tasks = [];
      await loadDashboardData();
      showToast(`${agentLabel()} created a draft plan.`);
    } catch (error) {
      // The request helper reports the actionable error.
    } finally {
      state.busy = false;
      render();
    }
  }

  async function approve() {
    if (!state.goal?.goalId || !currentUser) return requireSignIn();
    state.busy = true;
    render();
    try {
      const result = await request('/api/goal/approve', {
        method: 'POST',
        body: { agent: state.agent, goalId: state.goal.goalId },
      });
      state.goal = result.goal;
      state.tasks = result.tasks || [];
      await loadDashboardData();
      showToast(isMomentum() ? 'Sprint approved and tasks added to the board.' : 'Plan approved and milestones created.');
    } catch (error) {
      // The request helper reports the actionable error.
    } finally {
      state.busy = false;
      render();
    }
  }

  async function startCorrectionChat() {
    if (!state.goal?.goalId || !currentUser) return requireSignIn();
    state.busy = true;
    try {
      const result = await request('/api/goal/not-approve', {
        method: 'POST',
        body: { agent: state.agent, goalId: state.goal.goalId },
      });
      state.goal = result.goal;
      if (result.chat) state.chat.push(result.chat);
      state.chatOpen = true;
    } catch (error) {
      // The request helper reports the actionable error.
    } finally {
      state.busy = false;
      render();
      dashboard.querySelector('#goalChatInput')?.focus();
    }
  }

  async function sendChat(event) {
    event.preventDefault();
    const input = dashboard.querySelector('#goalChatInput');
    const message = input?.value.trim();
    if (!message || state.busy) return;
    const retryIndex = state.retryChatIndex;
    state.busy = true;
    if (Number.isInteger(retryIndex) && state.chat[retryIndex]) {
      state.chat[retryIndex].error = null;
    } else {
      state.chat.push({ role: 'user', message });
    }
    state.chatDraft = '';
    state.retryChatIndex = null;
    render();
    try {
      const result = await request('/api/goal/chat', {
        method: 'POST',
        body: { agent: state.agent, goalId: state.goal.goalId, message },
      });
      state.goal = result.goal;
      state.chat.push({ role: 'assistant', message: result.assistant_reply, what_changed: result.what_changed });
      showToast('Plan updated from your feedback.');
    } catch (error) {
      const failedIndex = Number.isInteger(retryIndex) ? retryIndex : state.chat.length - 1;
      if (state.chat[failedIndex]) state.chat[failedIndex].error = error.message || 'Request failed.';
      state.chatDraft = message;
    } finally {
      state.busy = false;
      render();
      dashboard.querySelector('#goalChatMessages')?.scrollTo({ top: 999999, behavior: 'smooth' });
      dashboard.querySelector('#goalChatInput')?.focus();
    }
  }

  function retryChat(index) {
    if (!Number.isInteger(index) || !state.chat[index] || state.busy) return;
    state.retryChatIndex = index;
    state.chatDraft = state.chat[index].message;
    dashboard.querySelector('#goalChatForm')?.requestSubmit();
  }

  async function beginVerification(taskId) {
    const task = state.tasks.find((item) => item.id === taskId);
    if (!task || !currentUser) return requireSignIn();
    state.activeTask = task;
    state.questions = [];
    state.answerValues = [];
    state.artifact = '';
    state.verificationFeedback = null;
    state.busy = true;
    render();
    try {
      const result = await request(`/api/tasks/${encodeURIComponent(task.id)}/complete`, {
        method: 'POST',
        body: { agent: state.agent },
      });
      state.questions = result.questions || result.asks || [];
      if (!state.questions.length) throw new Error('BearX returned no verification questions.');
    } catch (error) {
      if (error.message === 'BearX returned no verification questions.') showToast(error.message);
      state.activeTask = null;
    } finally {
      state.busy = false;
      render();
      dashboard.querySelector('#verificationAnswer0')?.focus();
    }
  }

  async function submitVerification() {
    if (!state.activeTask || state.busy) return;
    const count = isMomentum() ? 2 : 3;
    const answers = Array.from({ length: count }, (_, index) =>
      dashboard.querySelector(`#verificationAnswer${index}`)?.value.trim() || '');
    if (answers.some((answer) => !answer)) {
      showToast('Complete every answer before submitting.');
      return;
    }
    const artifact = dashboard.querySelector('#verificationArtifact')?.value.trim() || (isMomentum() ? answers[0] : null);
    state.answerValues = answers;
    state.artifact = artifact;
    state.busy = true;
    render();
    try {
      const result = await request(`/api/tasks/${encodeURIComponent(state.activeTask.id)}/verify`, {
        method: 'POST',
        body: {
          agent: state.agent,
          answers,
          artifact,
          questions: state.questions,
        },
      });
      state.verificationFeedback = result;
      state.tasks = state.tasks.map((task) => task.id === result.task.id ? result.task : task);
      if (result.passed) {
        await loadDashboardData();
        state.activeTask = null;
        state.verificationFeedback = null;
        state.answerValues = [];
        state.artifact = '';
        state.justPassed = true;
        window.setTimeout(() => {
          state.justPassed = false;
          if (state.agent) render();
        }, 1800);
        showToast(`Verified — ${Math.round(result.score * 100)}% · ${result.summary}`);
      } else {
        state.activeTask = state.tasks.find((task) => task.id === result.task.id) || state.activeTask;
        showToast(`Not quite yet — ${Math.round(result.score * 100)}%. Review BearX's feedback and retry.`);
      }
    } catch (error) {
      // The request helper reports the actionable error.
    } finally {
      state.busy = false;
      render();
    }
  }

  async function submitReschedule(event) {
    event.preventDefault();
    const message = dashboard.querySelector('#rescheduleMessage')?.value.trim();
    const goalId = state.goal?.goalId || state.goal?.goal_id;
    if (!message || !goalId || state.busy) return;
    state.rescheduleMessage = message;
    state.busy = true;
    render();
    try {
      const preferences = schedulePreferences();
      const result = await request('/api/reschedule', {
        method: 'POST',
        body: {
          agent: state.agent,
          goalId,
          constraint: message,
          hours_per_day: preferences.hours_per_day,
          work_days: preferences.work_days,
          unavailable_dates: preferences.unavailable_dates,
        },
      });
      state.goal = result.goal;
      state.tasks = result.tasks || [];
      state.lastReschedule = result;
      state.rescheduleMessage = '';
      await loadDashboardData();
      showToast(result.deadline_conflict
        ? 'Schedule updated, but it extends beyond the goal deadline. Review your capacity.'
        : result.assistant_reply || 'BearX updated the task schedule.');
    } catch (error) {
      // The request helper reports the actionable error.
    } finally {
      state.busy = false;
      render();
    }
  }

  function readSchedulePreferences(form) {
    const formData = new FormData(form);
    const hoursPerDay = Number(formData.get('hours_per_day'));
    const workDays = formData.getAll('work_days').map(Number);
    const unavailableText = String(formData.get('unavailable_dates') || '');
    const unavailableDates = unavailableText
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean);
    if (!Number.isFinite(hoursPerDay) || hoursPerDay < 0.25 || hoursPerDay > 24) {
      showToast('Daily focus time must be between 0.25 and 24 hours.');
      return null;
    }
    if (!workDays.length) {
      showToast('Select at least one working day.');
      return null;
    }
    if (unavailableDates.some((item) => !/^\d{4}-\d{2}-\d{2}$/.test(item) || Number.isNaN(Date.parse(`${item}T00:00:00`)))) {
      showToast('Enter unavailable dates as valid YYYY-MM-DD values separated by commas.');
      return null;
    }
    if (unavailableDates.some((item) => {
      const [year, month, day] = item.split('-').map(Number);
      const checked = new Date(Date.UTC(year, month - 1, day));
      return checked.getUTCFullYear() !== year || checked.getUTCMonth() !== month - 1 || checked.getUTCDate() !== day;
    })) {
      showToast('An unavailable date is not a real calendar date.');
      return null;
    }
    return {
      hours_per_day: hoursPerDay,
      work_days: workDays,
      unavailable_dates: Array.from(new Set(unavailableDates)),
    };
  }

  async function submitSchedulePlan(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const preferences = readSchedulePreferences(form);
    const goalId = state.goal?.goalId || state.goal?.goal_id;
    if (!preferences || !goalId || state.busy) return;
    state.busy = true;
    render();
    try {
      const result = await request('/api/schedule/plan', {
        method: 'POST',
        body: { agent: state.agent, goalId, ...preferences },
      });
      state.goal = result.goal;
      state.tasks = result.tasks || [];
      await loadDashboardData();
      showToast(result.deadline_conflict
        ? 'Schedule applied, but some tasks fall after the deadline.'
        : 'Schedule preferences applied to all pending tasks.');
    } catch (error) {
      // The request helper reports the actionable error.
    } finally {
      state.busy = false;
      render();
    }
  }

  async function saveTaskSchedule(taskId) {
    const task = state.tasks.find((item) => item.id === taskId);
    if (!task || state.busy || task.status === 'completed') return;
    const dateInput = dashboard.querySelector(`#schedule-date-${taskId}`);
    const priorityInput = dashboard.querySelector(`#schedule-priority-${taskId}`);
    const hoursInput = dashboard.querySelector(`#schedule-hours-${taskId}`);
    const dueDate = dateInput?.value;
    const estimatedHours = Number(hoursInput?.value);
    if (!dueDate) {
      showToast('Choose a due date for this task.');
      return;
    }
    if (!Number.isFinite(estimatedHours) || estimatedHours < 0.25 || estimatedHours > 24) {
      showToast('Task effort must be between 0.25 and 24 hours.');
      return;
    }
    state.busy = true;
    render();
    try {
      const result = await request(`/api/tasks/${encodeURIComponent(taskId)}/schedule`, {
        method: 'PATCH',
        body: {
          agent: state.agent,
          due_date: dueDate,
          priority: priorityInput?.value,
          estimated_hours: estimatedHours,
        },
      });
      state.tasks = state.tasks.map((item) => item.id === taskId ? result.task : item);
      await loadDashboardData();
      showToast('Task schedule and priority updated across your dashboards.');
    } catch (error) {
      // The request helper reports the actionable error.
    } finally {
      state.busy = false;
      render();
    }
  }

  async function remindLater(notificationId) {
    const goalId = state.goal?.goalId || state.goal?.goal_id;
    if (!goalId || state.busy) return;
    state.busy = true;
    render();
    try {
      const result = await request(`/api/notifications/${encodeURIComponent(notificationId)}/remind-later`, {
        method: 'POST',
        body: { agent: state.agent, goalId, minutes: 60 },
      });
      state.notifications = state.notifications.map((item) =>
        item.id === result.notification.id ? result.notification : item);
      showToast('Reminder delayed for one hour.');
    } catch (error) {
      // The request helper reports the actionable error.
    } finally {
      state.busy = false;
      render();
    }
  }

  async function dismissNotification(notificationId) {
    const goalId = state.goal?.goalId || state.goal?.goal_id;
    if (!goalId || state.busy) return;
    state.busy = true;
    render();
    try {
      await request(`/api/notifications/${encodeURIComponent(notificationId)}/dismiss`, {
        method: 'POST',
        body: { agent: state.agent, goalId },
      });
      state.notifications = state.notifications.filter((item) => item.id !== notificationId);
      showToast('Notification dismissed.');
    } catch (error) {
      // The request helper reports the actionable error.
    } finally {
      state.busy = false;
      render();
    }
  }

  async function deleteSchedule() {
    const goalId = state.goal?.goalId || state.goal?.goal_id;
    if (!goalId || state.busy) return;
    if (!window.confirm('Clear all due dates and reset schedule preferences? Tasks and progress will be kept.')) return;
    state.busy = true;
    render();
    try {
      const result = await request(`/api/goals/${encodeURIComponent(goalId)}/schedule`, {
        method: 'DELETE',
        body: { agent: state.agent },
      });
      state.tasks = result.tasks || [];
      await loadDashboardData();
      showToast('Schedule cleared. Your tasks and completion progress were kept.');
    } catch (error) {
      // The request helper reports the actionable error.
    } finally {
      state.busy = false;
      render();
    }
  }

  async function deleteTask(taskId) {
    if (state.busy || !state.tasks.some((task) => task.id === taskId)) return;
    if (!window.confirm('Delete this task and its verification history? This cannot be undone.')) return;
    state.busy = true;
    render();
    try {
      await request(`/api/tasks/${encodeURIComponent(taskId)}`, {
        method: 'DELETE',
        body: { agent: state.agent },
      });
      state.tasks = state.tasks.filter((task) => task.id !== taskId);
      if (state.activeTask?.id === taskId) {
        state.activeTask = null;
        state.verificationFeedback = null;
      }
      await loadDashboardData();
      showToast('Task and its verification history deleted.');
    } catch (error) {
      // The request helper reports the actionable error.
    } finally {
      state.busy = false;
      render();
    }
  }

  async function deleteGoal() {
    const goalId = state.goal?.goalId || state.goal?.goal_id;
    if (!goalId || state.busy) return;
    if (!window.confirm('Delete this goal and all of its tasks, schedule, chat, verification history, and notifications? This cannot be undone.')) return;
    state.busy = true;
    render();
    try {
      await request(`/api/goals/${encodeURIComponent(goalId)}`, {
        method: 'DELETE',
        body: { agent: state.agent },
      });
      state.goal = null;
      state.tasks = [];
      state.chat = [];
      state.chatOpen = false;
      state.lastReschedule = null;
      state.detailsDraft = '';
      state.deadline = '';
      state.busy = false;
      await loadCurrentGoal();
      showToast('Goal and related dashboard data deleted.');
    } catch (error) {
      // The request helper reports the actionable error.
    } finally {
      state.busy = false;
      render();
    }
  }

  function startNewGoal() {
    if (state.busy) return;
    state.goal = null;
    state.tasks = [];
    state.schedule = null;
    state.analytics = null;
    state.notifications = [];
    state.chat = [];
    state.chatDraft = '';
    state.chatOpen = false;
    state.detailsDraft = '';
    state.deadline = '';
    state.lastReschedule = null;
    state.view = 'Goal Studio';
    render();
  }

  function goToView(view) {
    if (!['Goal Studio', 'Task Management', 'Scheduling', 'AI Rescheduling', 'Analytics', 'Notifications'].includes(view)) return;
    state.view = view;
    window.dispatchEvent(new CustomEvent('bearx:switch-workspace-page', { detail: { page: view } }));
    render();
    if (!state.agent || !currentUser) return;
    if (view === 'Goal Studio' || view === 'Task Management') {
      loadCurrentGoal();
      return;
    }
    const requestedView = view;
    loadDashboardData().then(() => {
      if (state.view === requestedView) render();
    });
  }

  async function refreshDashboard() {
    if (!state.goal || state.busy) {
      showToast('Create or load a goal before refreshing dashboard data.');
      return;
    }
    state.busy = true;
    render();
    try {
      await loadDashboardData();
      showToast('Dashboard data refreshed.');
    } finally {
      state.busy = false;
      render();
    }
  }

  async function moveTask(taskId, column) {
    const task = state.tasks.find((item) => item.id === taskId);
    if (!task || state.moving) return;
    const originalColumn = task.column;
    if (originalColumn === column) return;
    task.column = column;
    render();
    state.moving = true;
    try {
      const saved = await request(`/api/tasks/${encodeURIComponent(taskId)}/move`, {
        method: 'PATCH',
        body: { agent: state.agent, column },
      });
      state.tasks = state.tasks.map((item) => item.id === taskId ? saved : item);
      showToast(`Task moved to ${column === 'todo' ? 'To Do' : column === 'doing' ? 'Doing' : 'Done'}.`);
    } catch (error) {
      const current = state.tasks.find((item) => item.id === taskId);
      if (current) current.column = originalColumn;
    } finally {
      state.moving = false;
      render();
    }
  }

  async function addTask(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const formData = new FormData(form);
    const task = Object.fromEntries(formData.entries());
    state.busy = true;
    render();
    try {
      const saved = await request(`/api/goals/${encodeURIComponent(state.goal.goalId)}/tasks`, {
        method: 'POST',
        body: {
          agent: state.agent,
          title: task.title,
          time_box: task.time_box,
          description: task.description,
          acceptance_criteria: task.acceptance_criteria,
          priority: task.priority || 'medium',
          estimated_hours: Number(task.estimated_hours || 2),
        },
      });
      state.tasks.push(saved);
      state.addTaskOpen = false;
      await loadDashboardData();
      showToast('Task added to To Do.');
    } catch (error) {
      // The request helper reports the actionable error.
    } finally {
      state.busy = false;
      render();
    }
  }

  function bindDragEvents() {
    dashboard.querySelectorAll('[data-drag-task]').forEach((card) => {
      card.addEventListener('dragstart', (event) => {
        event.dataTransfer.setData('text/plain', card.dataset.dragTask);
        card.classList.add('is-dragging');
      });
      card.addEventListener('dragend', () => card.classList.remove('is-dragging'));
    });
    dashboard.querySelectorAll('[data-column]').forEach((column) => {
      column.addEventListener('dragover', (event) => {
        event.preventDefault();
        column.classList.add('is-over');
      });
      column.addEventListener('dragleave', (event) => {
        if (!column.contains(event.relatedTarget)) column.classList.remove('is-over');
      });
      column.addEventListener('drop', (event) => {
        event.preventDefault();
        column.classList.remove('is-over');
        const id = event.dataTransfer.getData('text/plain');
        if (id) moveTask(id, column.dataset.column);
      });
    });
  }

  function bindCommonEvents() {
    dashboard.querySelectorAll('[data-action]').forEach((element) => {
      if (element.dataset.bound === 'true') return;
      element.dataset.bound = 'true';
      element.addEventListener(element.tagName === 'FORM' ? 'submit' : 'click', (event) => {
        if (element.dataset.action === 'close-chat') {
          state.chatOpen = false;
          render();
        } else if (element.dataset.action === 'skill') {
          const skill = element.dataset.skill;
          if (state.skills.has(skill)) state.skills.delete(skill);
          else state.skills.add(skill);
          render();
        } else if (element.dataset.action === 'switch-agent') {
          switchToSelector();
        } else if (element.dataset.action === 'analyze') {
          analyze();
        } else if (element.dataset.action === 'approve') {
          approve();
        } else if (element.dataset.action === 'not-approve') {
          startCorrectionChat();
        } else if (element.dataset.action === 'verify-task') {
          beginVerification(element.dataset.taskId);
        } else if (element.dataset.action === 'close-verification') {
          state.activeTask = null;
          state.verificationFeedback = null;
          render();
        } else if (element.dataset.action === 'submit-verification') {
          submitVerification();
        } else if (element.dataset.action === 'toggle-add-task') {
          state.addTaskOpen = !state.addTaskOpen;
          render();
        } else if (element.dataset.action === 'sign-in') {
          requireSignIn();
        } else if (element.dataset.action === 'remind-later') {
          remindLater(element.dataset.notificationId);
        } else if (element.dataset.action === 'retry-chat') {
          retryChat(Number(element.dataset.chatIndex));
        } else if (element.dataset.action === 'save-task-schedule') {
          saveTaskSchedule(element.dataset.taskId);
        } else if (element.dataset.action === 'dismiss-notification') {
          dismissNotification(element.dataset.notificationId);
        } else if (element.dataset.action === 'delete-schedule') {
          deleteSchedule();
        } else if (element.dataset.action === 'delete-task') {
          deleteTask(element.dataset.taskId);
        } else if (element.dataset.action === 'delete-goal') {
          deleteGoal();
        } else if (element.dataset.action === 'new-goal') {
          startNewGoal();
        } else if (element.dataset.action === 'go-view') {
          goToView(element.dataset.view);
        } else if (element.dataset.action === 'refresh-dashboard') {
          refreshDashboard();
        }
      });
    });
    dashboard.querySelector('#goalDetails')?.addEventListener('input', (event) => {
      state.detailsDraft = event.target.value;
      const count = dashboard.querySelector('#goalCharCount');
      if (count) count.textContent = `${event.target.value.length}/10000`;
    });
    dashboard.querySelector('#goalDeadline')?.addEventListener('input', (event) => {
      state.deadline = event.target.value;
    });
    dashboard.querySelector('#goalChatForm')?.addEventListener('submit', sendChat);
    dashboard.querySelector('#goalChatInput')?.addEventListener('input', (event) => {
      state.chatDraft = event.target.value;
    });
    dashboard.querySelector('#goalChatInput')?.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        dashboard.querySelector('#goalChatForm')?.requestSubmit();
      }
    });
    dashboard.querySelector('#goalAddTaskForm')?.addEventListener('submit', addTask);
    dashboard.querySelector('#goalRescheduleForm')?.addEventListener('submit', submitReschedule);
    dashboard.querySelector('#goalScheduleForm')?.addEventListener('submit', submitSchedulePlan);
    dashboard.querySelectorAll('[data-char-for]').forEach((counter) => {
      const input = dashboard.querySelector(`#${counter.dataset.charFor}`);
      input?.addEventListener('input', () => { counter.textContent = String(input.value.length); });
    });
    dashboard.querySelector('#verificationArtifact')?.addEventListener('input', (event) => {
      state.artifact = event.target.value;
    });
    dashboard.querySelectorAll('#verificationAnswer0, #verificationAnswer1, #verificationAnswer2').forEach((textarea, index) => {
      textarea.addEventListener('input', () => {
        state.answerValues[index] = textarea.value;
      });
      textarea.addEventListener('keydown', (event) => {
        if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
          event.preventDefault();
          submitVerification();
        }
      });
    });
  }

  selector.querySelectorAll('[data-agent-choice]').forEach((button) => {
    button.addEventListener('click', () => openAgent(button.dataset.agentChoice));
  });
  window.addEventListener('bearx:goals-ready', async () => {
    if (!goalsPage.classList.contains('hidden')) {
      const saved = getSavedAgent();
      if (!state.agent && saved) state.agent = saved;
      if (state.agent && currentUser) await loadCurrentGoal();
      else render();
    }
  });
  document.querySelectorAll([
    '[data-nav="Goal Studio"]',
    '[data-nav="Task Management"]',
    '[data-nav="Scheduling"]',
    '[data-nav="AI Rescheduling"]',
    '[data-nav="Analytics"]',
    '[data-nav="Notifications"]',
  ].join(',')).forEach((button) => {
    button.addEventListener('click', () => {
      goToView(button.dataset.nav);
    });
  });

  const savedAgent = getSavedAgent();
  if (savedAgent) state.agent = savedAgent;
  render();
  window.addEventListener('load', () => {
    if (!goalsPage.classList.contains('hidden')) {
      if (state.agent && currentUser) loadCurrentGoal();
      else render();
    }
  }, { once: true });
})();
