(function () {
  function enhance(select) {
    if (select.dataset.enhanced) return;
    select.dataset.enhanced = '1';
    var wrapper = document.createElement('div');
    wrapper.className = 'searchable-select';
    select.parentNode.insertBefore(wrapper, select);
    wrapper.appendChild(select);
    var input = document.createElement('input');
    input.type = 'text';
    input.className = 'form-control form-control-sm mb-1';
    input.placeholder = 'Search, then pick below';
    wrapper.insertBefore(input, select);
    var options = Array.from(select.options).filter(function (o) { return o.value !== ''; });

    function visible() {
      return options.filter(function (o) { return !o.hidden; });
    }
    function pick(opt) {
      if (!opt) return;
      select.value = opt.value;
      input.value = opt.text;
    }
    function filter() {
      var q = input.value.toLowerCase().trim();
      options.forEach(function (opt) {
        opt.hidden = q !== '' && opt.text.toLowerCase().indexOf(q) === -1;
      });
      if (!q) {
        select.value = '';
        return;
      }
      var shown = visible();
      if (shown.length === 1) pick(shown[0]);
    }
    input.addEventListener('input', function () {
      if (select.value && input.value !== select.selectedOptions[0].text) select.value = '';
      filter();
    });
    input.addEventListener('blur', function () {
      if (!select.value) {
        var shown = visible();
        if (shown.length === 1) pick(shown[0]);
      }
    });
    select.addEventListener('change', function () {
      if (select.selectedOptions.length) input.value = select.selectedOptions[0].text;
      options.forEach(function (o) { o.hidden = false; });
    });
    // A typed search that matches one person is a selection even if the user
    // presses Send without clicking the option.
    var form = select.closest('form');
    if (form) {
      form.addEventListener('submit', function () {
        if (select.value) return;
        var q = input.value.toLowerCase().trim();
        if (!q) return;
        var shown = visible();
        if (shown.length === 1) pick(shown[0]);
        else {
          var exact = options.find(function (o) { return o.text.toLowerCase() === q; });
          if (exact) pick(exact);
        }
      });
    }
  }
  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('select.searchable').forEach(enhance);
  });
})();
