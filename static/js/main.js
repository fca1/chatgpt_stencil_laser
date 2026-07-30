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

  const autoModal = document.querySelector('.modal[data-auto-show="true"]');
  if (autoModal) {
    bootstrap.Modal.getOrCreateInstance(autoModal).show();
  }
})();
