document.addEventListener("DOMContentLoaded", function () {
  var modeField = document.getElementById("id_audio_mode");
  if (!modeField) return;

  function rowFor(fieldName) {
    var input = document.getElementById("id_" + fieldName);
    return input ? input.closest(".form-row") : null;
  }

  var singleRow = rowFor("audio_file");
  var partRows = ["audio_file_part1", "audio_file_part2", "audio_file_part3", "audio_file_part4"].map(rowFor);

  function apply() {
    var isSingle = modeField.value === "single";
    if (singleRow) singleRow.style.display = isSingle ? "" : "none";
    partRows.forEach(function (row) {
      if (row) row.style.display = isSingle ? "none" : "";
    });
  }

  modeField.addEventListener("change", apply);
  apply();
});
