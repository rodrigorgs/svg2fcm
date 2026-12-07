const byId = id => document.getElementById(id);
const drop = byId('drop'), input = byId('file'), convert = byId('convert');
let source, previewUrl, revision = 0;
async function select(file) {
  if (!file) return;
  const current = ++revision;
  source = null;
  convert.disabled = true;
  try {
    if (file.size > 16 * 1024 * 1024) throw Error('Choose an SVG smaller than 16 MB.');
    const xml = new DOMParser().parseFromString(await file.text(), 'image/svg+xml');
    if (xml.documentElement.localName !== 'svg' || xml.querySelector('parsererror')) throw Error('Choose a valid SVG file.');
    if (current !== revision) return;
    const pages = Array.from(xml.getElementsByTagNameNS('http://www.inkscape.org/namespaces/inkscape', 'page'));
    byId('page').replaceChildren(...pages.map((p, i) => new Option(p.getAttribute('inkscape:label') || p.getAttribute('label') || `Page ${i+1}`, i)));
    byId('pagePicker').hidden = pages.length < 2;
    URL.revokeObjectURL(previewUrl);
    previewUrl = URL.createObjectURL(new Blob([file], {type:'image/svg+xml'}));
    byId('art').src = previewUrl;
    byId('art').alt = file.name;
    byId('art').parentElement.classList.add('loaded');
    byId('name').textContent = file.name;
    byId('kind').textContent = 'SVG';
    source = file;
    convert.disabled = false;
    byId('status').textContent = 'Ready to convert.';
  } catch (error) { if (current === revision) byId('status').textContent = error.message; }
}
drop.onclick = () => input.click();
input.onchange = () => { select(input.files[0]); input.value = ''; };
drop.ondragover = event => { event.preventDefault(); drop.classList.add('over'); };
drop.ondragleave = () => drop.classList.remove('over');
drop.ondrop = event => { event.preventDefault(); drop.classList.remove('over'); select(event.dataTransfer.files[0]); };
byId('sample').onclick = async () => select(new File([await (await fetch('/sample.svg')).blob()], 'Floral study.svg'));
convert.onclick = async () => {
  const file = source;
  convert.disabled = drop.disabled = byId('page').disabled = byId('sample').disabled = true;
  drop.ondrop = event => event.preventDefault();
  byId('status').textContent = 'Converting vector paths…';
  try {
    const response = await fetch('/convert', {method:'POST',headers:{'Content-Type':'image/svg+xml','X-SVG-Page':byId('page').value || '0'},body:file});
    if (!response.ok) throw Error(await response.text());
    const link = document.createElement('a');
    link.href = URL.createObjectURL(await response.blob());
    link.download = file.name.replace(/\.svg$/i,'') + (byId('pagePicker').hidden ? '' : '-page-' + (Number(byId('page').value) + 1)) + '.fcm';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    byId('status').textContent = 'FCM download started.';
  } catch (error) { byId('status').textContent = error.message; }
  finally {
    convert.disabled = drop.disabled = byId('page').disabled = byId('sample').disabled = false;
    drop.ondrop = event => { event.preventDefault(); drop.classList.remove('over'); select(event.dataTransfer.files[0]); };
  }
};
