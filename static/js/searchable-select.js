(function () {
  function enhance(select) {
    if (select.dataset.enhanced) return;
    select.dataset.enhanced = '1';

    var options = Array.from(select.options)
      .filter(function (o) { return o.value !== ''; })
      .map(function (o) { return { value: o.value, label: o.text.trim() }; });

    var wrapper = document.createElement('div');
    wrapper.className = 'combo';
    select.parentNode.insertBefore(wrapper, select);
    wrapper.appendChild(select);
    select.style.display = 'none';

    var input = document.createElement('input');
    input.type = 'text';
    input.autocomplete = 'off';
    input.className = 'form-control form-control-sm combo__input';
    input.placeholder = select.dataset.placeholder || 'Search by name';
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-expanded', 'false');
    input.setAttribute('aria-label', select.getAttribute('aria-label') || 'Search and select');
    wrapper.appendChild(input);

    var menu = document.createElement('div');
    menu.className = 'combo__menu';
    menu.setAttribute('role', 'listbox');
    document.body.appendChild(menu);

    var filtered = options.slice();
    var active = -1;
    var open = false;

    function chosen() {
      var opt = select.selectedOptions[0];
      return opt && opt.value ? opt.text.trim() : '';
    }
    function setValue(option) {
      select.value = option ? option.value : '';
      input.value = option ? option.label : '';
      select.dispatchEvent(new Event('change', { bubbles: true }));
      close();
    }
    function place() {
      var r = input.getBoundingClientRect();
      var below = window.innerHeight - r.bottom;
      var height = Math.min(260, Math.max(140, below - 16));
      if (below < 160 && r.top > below) {
        height = Math.min(260, Math.max(140, r.top - 16));
        menu.style.top = (r.top - height - 4) + 'px';
      } else {
        menu.style.top = (r.bottom + 4) + 'px';
      }
      menu.style.left = r.left + 'px';
      menu.style.width = Math.max(r.width, 220) + 'px';
      menu.style.maxHeight = height + 'px';
    }
    function render() {
      var q = input.value.toLowerCase().trim();
      filtered = options.filter(function (o) {
        return !q || o.label.toLowerCase().indexOf(q) !== -1;
      });
      menu.innerHTML = '';
      if (!filtered.length) {
        var empty = document.createElement('div');
        empty.className = 'combo__empty';
        empty.textContent = 'No matches';
        menu.appendChild(empty);
      }
      filtered.forEach(function (option, index) {
        var item = document.createElement('button');
        item.type = 'button';
        item.className = 'combo__option' + (index === active ? ' is-active' : '') +
          (option.value === select.value ? ' is-selected' : '');
        item.textContent = option.label;
        item.setAttribute('role', 'option');
        item.addEventListener('mousedown', function (event) {
          event.preventDefault();
          setValue(option);
        });
        menu.appendChild(item);
      });
      if (open) place();
    }
    function show() {
      if (!open) {
        open = true;
        active = -1;
        menu.style.display = 'block';
        input.setAttribute('aria-expanded', 'true');
      }
      place();
      render();
    }
    function close() {
      open = false;
      menu.style.display = 'none';
      input.setAttribute('aria-expanded', 'false');
      active = -1;
    }
    function highlight(index) {
      if (!filtered.length) return;
      active = (index + filtered.length) % filtered.length;
      render();
      var item = menu.children[active];
      if (item && item.scrollIntoView) item.scrollIntoView({ block: 'nearest' });
    }

    input.value = chosen();
    input.addEventListener('focus', function () { input.select(); show(); });
    input.addEventListener('input', function () {
      var next = options.filter(function (o) { return o.label === input.value; })[0];
      select.value = next ? next.value : '';
      show();
    });
    input.addEventListener('keydown', function (event) {
      if (event.key === 'ArrowDown') { event.preventDefault(); show(); highlight(active + 1); }
      else if (event.key === 'ArrowUp') { event.preventDefault(); show(); highlight(active - 1); }
      else if (event.key === 'Enter') {
        if (open && active >= 0 && filtered[active]) { event.preventDefault(); setValue(filtered[active]); }
        else if (open && input.value) {
          var exact = options.filter(function (o) { return o.label.toLowerCase() === input.value.toLowerCase(); })[0];
          if (exact) { event.preventDefault(); setValue(exact); }
        }
      } else if (event.key === 'Escape') { close(); }
      else if (event.key === 'Tab') { close(); }
    });
    input.addEventListener('blur', function () {
      window.setTimeout(function () {
        if (!open) return;
        if (document.activeElement === input || menu.contains(document.activeElement)) return;
        if (!select.value && input.value) {
          var exact = options.filter(function (o) { return o.label.toLowerCase() === input.value.toLowerCase(); })[0];
          if (exact) setValue(exact);
        }
        close();
      }, 120);
    });
    document.addEventListener('mousedown', function (event) {
      if (open && !wrapper.contains(event.target) && !menu.contains(event.target)) close();
    });
    window.addEventListener('resize', function () { if (open) place(); });
    window.addEventListener('scroll', function () { if (open) place(); }, true);

    var form = select.closest('form');
    if (form) {
      form.addEventListener('submit', function () {
        if (select.value) return;
        var q = input.value.toLowerCase().trim();
        if (!q) return;
        var exact = options.filter(function (o) { return o.label.toLowerCase() === q; })[0];
        var matches = options.filter(function (o) { return o.label.toLowerCase().indexOf(q) !== -1; });
        if (exact) select.value = exact.value;
        else if (matches.length === 1) select.value = matches[0].value;
      });
    }
  }

  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('select.searchable').forEach(enhance);
  });
})();
