document.addEventListener("DOMContentLoaded", () => {
  const mensajes = [...document.querySelectorAll("#mensajes span")];
  if (mensajes.length && window.Swal) {
    Swal.fire({icon: mensajes.some(m => m.dataset.tipo.includes("error")) ? "error" : "info", text: mensajes.map(m => m.textContent).join("\n")});
  } else if (mensajes.length) {
    alert(mensajes.map(m => m.textContent).join("\n"));
  }
  document.querySelectorAll("button.confirmar").forEach(boton => {
    boton.addEventListener("click", async evento => {
      evento.preventDefault();
      const confirmado = window.Swal ? (await Swal.fire({text: boton.dataset.mensaje, icon: "question", showCancelButton: true, confirmButtonText: "Confirmar", cancelButtonText: "Cancelar"})).isConfirmed : confirm(boton.dataset.mensaje);
      if (confirmado) boton.form.requestSubmit();
    });
  });
  const agregar = document.getElementById("agregar-linea");
  if (agregar) agregar.addEventListener("click", () => {
    const total = document.querySelector('[name$="-TOTAL_FORMS"]');
    const plantilla = document.getElementById("linea-vacia").innerHTML.replaceAll("__prefix__", total.value);
    document.getElementById("lineas").insertAdjacentHTML("beforeend", plantilla);
    total.value = Number(total.value) + 1;
  });
  const zona = document.getElementById("zona-archivo");
  if (zona) {
    const archivo = zona.querySelector('input[type="file"]');
    ["dragenter", "dragover"].forEach(nombre => zona.addEventListener(nombre, evento => {
      evento.preventDefault();
      zona.classList.add("activa");
    }));
    ["dragleave", "drop"].forEach(nombre => zona.addEventListener(nombre, evento => {
      evento.preventDefault();
      zona.classList.remove("activa");
    }));
    zona.addEventListener("drop", evento => {
      if (evento.dataTransfer.files.length === 1) archivo.files = evento.dataTransfer.files;
    });
  }
  const actual = document.querySelector(`.barra nav a[href="${window.location.pathname}"]`);
  if (actual) actual.setAttribute("aria-current", "page");
});
