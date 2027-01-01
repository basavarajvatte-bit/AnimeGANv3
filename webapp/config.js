/* Real2Anime Studio — runtime config.
 *
 * API_BASE_URL = address of the optional conversion backend (the FastAPI
 * service in ../backend). Leave it empty ("") and the page converts on the
 * phone instead: AnimeGANv3 runs in the browser (onnxruntime-web + WebCodecs),
 * no server and no upload needed. That is the default, so a normal user never
 * has to type a server URL.
 *
 * To use a deployed backend instead (faster, longer clips), set:
 *   window.R2A_CONFIG = { API_BASE_URL: "https://real2anime-api.example.com" };
 *
 * A developer can still open the page with ?dev=1 to point it at any server
 * from the "Conversion server (developer)" box; that URL is kept in
 * localStorage on that device only.
 */
window.R2A_CONFIG = {
  API_BASE_URL: ""
};
