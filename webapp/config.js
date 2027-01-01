/* Real2Anime Studio — runtime config.
 *
 * API_BASE_URL is the address of the conversion backend (the FastAPI service in
 * ../backend). Leave it empty to have the user type the address in the page's
 * "Conversion server" box (it is then remembered in localStorage).
 * For GitHub Pages, set it to your deployed backend URL, e.g.
 *   window.R2A_CONFIG = { API_BASE_URL: "https://real2anime-api.example.com" };
 */
window.R2A_CONFIG = {
  API_BASE_URL: ""
};
