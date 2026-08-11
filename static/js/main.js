(function () {
  const alerts = document.querySelectorAll('.alert-dismissible');
  alerts.forEach((alert) => {
    window.setTimeout(() => {
      const instance = bootstrap.Alert.getOrCreateInstance(alert);
      instance.close();
    }, 7000);
  });

  const ecStencilCheckbox = document.getElementById('ecstencil_enabled');
  const ecStencilFields = document.querySelectorAll('.ecstencil-files');
  const updateEcStencilFields = () => {
    ecStencilFields.forEach((field) => field.classList.toggle('d-none', !ecStencilCheckbox?.checked));
  };
  if (ecStencilCheckbox) {
    ecStencilCheckbox.addEventListener('change', updateEcStencilFields);
    updateEcStencilFields();
  }

  const setTabInUrl = (name) => {
    const url = new URL(window.location.href);
    url.searchParams.set('tab', name);
    window.history.replaceState({}, '', url);
  };

  document.querySelectorAll('[data-tab-name]').forEach((tab) => {
    tab.addEventListener('shown.bs.tab', () => setTabInUrl(tab.dataset.tabName));
  });

  document.querySelectorAll('[data-open-workflow-tab]').forEach((button) => {
    button.addEventListener('click', () => {
      const name = button.dataset.openWorkflowTab;
      const tab = document.querySelector(`[data-tab-name="${name}"]`);
      if (tab) {
        bootstrap.Tab.getOrCreateInstance(tab).show();
        window.scrollTo({ top: 0, behavior: 'smooth' });
      }
    });
  });

  document.querySelectorAll('[data-confirm-reset]').forEach((form) => {
    form.addEventListener('submit', (event) => {
      if (!window.confirm('Réinitialiser ce travail et revenir à zéro ?')) {
        event.preventDefault();
      }
    });
  });

  const autoModal = document.querySelector('.modal[data-auto-show="true"]');
  if (autoModal) {
    bootstrap.Modal.getOrCreateInstance(autoModal).show();
  }
})();
