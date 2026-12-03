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
    input.placeholder = 'Type to filter...';
    wrapper.insertBefore(input, select);
    var options = Array.from(select.options);
    input.addEventListener('input', function () {
      var q = input.value.toLowerCase();
      options.forEach(function (opt) {
        if (opt.value === '') { opt.hidden = false; return; }
        opt.hidden = opt.text.toLowerCase().indexOf(q) === -1;
      });
    });
  }
  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('select.searchable').forEach(enhance);
  });
})();
