// Practice drill admin form: make "Parts to include" tick-to-choose buttons
// that follow the chosen skill, and show only that skill's test.
//   Listening -> Section 1..4        Reading -> Passage 1..3
// The stored values stay the raw part/section numbers; only the labels and
// which buttons are visible change.
(function () {
  function ready(fn) {
    if (document.readyState !== "loading") fn();
    else document.addEventListener("DOMContentLoaded", fn);
  }

  ready(function () {
    var skill = document.getElementById("id_skill");
    if (!skill) return;

    var examType = document.getElementById("id_exam_type");
    var partsRow = document.querySelector(".field-include_parts");
    var lisRow = document.querySelector(".field-listening_test");
    var readRow = document.querySelector(".field-reading_test");

    function checkboxes() {
      return partsRow
        ? Array.prototype.slice.call(partsRow.querySelectorAll('input[type="checkbox"]'))
        : [];
    }

    function paintLabel(input) {
      var label = input.closest("label");
      if (label) label.classList.toggle("wk-on", input.checked);
    }

    function sync() {
      var isReading = skill.value === "reading";
      var isListening = skill.value === "listening";
      var isCefr = examType && examType.value === "cefr";
      var unit = isReading ? (isCefr ? "Part" : "Passage") : (isCefr ? "Part" : "Section");
      var maxN = isCefr ? (isReading ? 5 : 6) : (isReading ? 3 : 4);

      checkboxes().forEach(function (input) {
        var n = parseInt(input.value, 10);
        var wrap = input.closest("label") ? input.closest("label").parentElement : input.parentElement;

        // Hide the parts this skill doesn't have, and untick them so a stale
        // "Passage 4" can't linger when switching Reading -> Listening -> Reading.
        var show = n <= maxN;
        if (wrap) wrap.style.display = show ? "" : "none";
        if (!show && input.checked) input.checked = false;

        // Relabel: the text node sits right after the <input> inside the <label>.
        var textNode = input.nextSibling;
        var text = " " + unit + " " + n;
        if (textNode && textNode.nodeType === 3) textNode.nodeValue = text;
        else if (input.parentNode) input.parentNode.appendChild(document.createTextNode(text));

        paintLabel(input);
        if (!input._wkBound) {
          input.addEventListener("change", function () { paintLabel(input); });
          input._wkBound = true;
        }
      });

      // One skill at a time: only its test picker is shown.
      if (lisRow) lisRow.style.display = isReading ? "none" : "";
      if (readRow) readRow.style.display = isListening ? "none" : "";
    }

    skill.addEventListener("change", sync);
    if (examType) examType.addEventListener("change", sync);
    sync();
  });
})();
