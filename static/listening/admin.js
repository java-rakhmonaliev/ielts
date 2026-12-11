document.addEventListener("DOMContentLoaded", function () {
  var modeField = document.getElementById("id_audio_mode");
  if (!modeField) return;

  var examTypeField = document.getElementById("id_exam_type");
  var playsTwiceInput = document.getElementById("id_audio_plays_twice");

  function rowFor(fieldName) {
    var input = document.getElementById("id_" + fieldName);
    if (input) {
      var row = input.closest(".form-row") || input.closest("div.flex-container");
      if (row) return row;
    }
    return document.querySelector(".field-" + fieldName);
  }

  var singleRow = rowFor("audio_file");
  var playsTwiceRow = rowFor("audio_plays_twice");
  var ieltsPartRows = ["audio_file_part1", "audio_file_part2", "audio_file_part3", "audio_file_part4"].map(rowFor);
  var cefrExtraPartRows = ["audio_file_part5", "audio_file_part6"].map(rowFor);

  var audioDescription = singleRow && singleRow.closest("fieldset")
    ? singleRow.closest("fieldset").querySelector(".description")
    : null;

  var lastExamType = examTypeField ? examTypeField.value : "ielts";

  function apply() {
    var examType = examTypeField ? (examTypeField.value || "ielts") : "ielts";
    var isCefr = examType === "cefr";
    var isSingle = modeField.value === "single";

    // Playback repetition: CEFR-only option (auto-enabled when switching to CEFR,
    // cleared and hidden when IELTS is selected).
    if (playsTwiceRow) {
      playsTwiceRow.style.display = isCefr ? "" : "none";
    }
    if (playsTwiceInput) {
      if (!isCefr) {
        playsTwiceInput.checked = false;
      } else if (lastExamType !== "cefr" && examType === "cefr") {
        playsTwiceInput.checked = true;
      }
    }
    lastExamType = examType;

    if (singleRow) singleRow.style.display = isSingle ? "" : "none";

    // Parts 1–4 appear only in per_part mode.
    ieltsPartRows.forEach(function (row) {
      if (row) row.style.display = isSingle ? "none" : "";
    });

    // Parts 5–6 appear ONLY when both CEFR and per_part are selected.
    cefrExtraPartRows.forEach(function (row) {
      if (row) row.style.display = (isCefr && !isSingle) ? "" : "none";
    });

    if (audioDescription) {
      audioDescription.textContent = isCefr
        ? "CEFR Multi-level tests use either one continuous recording or six separate part files (Parts 1–6), and audio plays twice."
        : "IELTS tests use either one continuous recording or four separate section files (Parts 1–4).";
    }
  }

  modeField.addEventListener("change", apply);
  if (examTypeField) examTypeField.addEventListener("change", apply);
  apply();
});
