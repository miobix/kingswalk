import { PlantDiagram } from "./Diagram";
import type { Plant } from "./api";

const UNIT_TEXT: [string, string, string][] = [
  ["Reactor", "R-100", "Where the reactions happen. Its pressure, level and temperature are the most watched numbers in the plant; cooling water valve XMV(10) holds the temperature."],
  ["Condenser", "E-100", "Cools the hot gas leaving the reactor so that the products turn liquid. Its own cooling water valve is XMV(11)."],
  ["Separator", "V-100", "Splits the cooled stream: liquid falls to the bottom and leaves through valve XMV(7) to the stripper; vapour leaves at the top."],
  ["Compressor", "K-100", "Sends the separator vapour back to the reactor as recycle. A small purge stream, valve XMV(6), lets inert gas out so it does not build up."],
  ["Stripper", "C-100", "Uses steam to strip the last light components out of the liquid; feed A and C enters here too. The product G and H leaves at the bottom through valve XMV(8)."],
];

export function AboutPage({ plant }: { plant: Plant | null }) {
  const faults = plant ? Object.entries(plant.faults) : [];
  return (
    <main className="page narrow">
      <div>
        <h1>About the plant</h1>
        <p className="lead big">The plant in this console is the Tennessee Eastman process: a model of a real chemical plant, published by Eastman Chemical Company in 1993 so that control and monitoring methods could be tested on the same process. It runs continuously, making two products from four raw materials, under automatic control.</p>
      </div>

      <section aria-labelledby="a1" className="panel">
        <h2 id="a1" className="bar">How material flows through it</h2>
        <div className="pad">
          <div className="about-plant">
            <PlantDiagram variant="thumbnail" alt="Simplified plant: feeds A, D and E into the reactor; reactor to condenser to separator; separator vapour through the compressor back to the reactor, with a purge; separator liquid to the stripper, which also takes feed A and C and sends out the product." />
          </div>
          <p className="prose">Gases A, D and E feed the reactor, where they react to make the products G and H, plus a little unwanted F. The reaction gives off heat, so cooling water runs through a coil inside the reactor. Everything leaving the reactor then follows one loop:</p>
          <dl className="units">
            {UNIT_TEXT.map(([name, tag, text]) => (
              <div key={tag}><dt><b>{name}</b><span className="muted small block">{tag}</span></dt><dd>{text}</dd></div>
            ))}
          </dl>
        </div>
      </section>

      <section aria-labelledby="a2" className="panel">
        <h2 id="a2" className="bar">What is measured</h2>
        <div className="pad prose">
          <p>The plant reports 52 signals every 3 minutes. <b>XMEAS(1) to XMEAS(41)</b> are measurements: flows, temperatures, pressures, levels, and the make-up of three gas and liquid streams from analyzers. <b>XMV(1) to XMV(11)</b> are valve positions, set by the control system.</p>
          <p>The analyzers are slower: they report every 6 or 15 minutes, so their trends move in steps.</p>
          <p>Because the plant is under automatic control, a problem often shows first in the valves. When the reactor needs more cooling, the controller opens the cooling water valve XMV(10) and the reactor temperature barely moves.</p>
        </div>
      </section>

      <section aria-labelledby="a3" className="panel">
        <h2 id="a3" className="bar">What can go wrong</h2>
        <div className="pad">
          <p className="prose">The model defines 20 faults, IDV(1) to IDV(20). The console works with the {faults.length || 17} listed here. Faults 3, 9 and 15 are left out because they are not distinguishable from normal operation in the data. Five faults are unknown by design: the model's authors never said what they are.</p>
          <table className="faults">
            <thead><tr><th scope="col">Fault</th><th scope="col">What changes</th></tr></thead>
            <tbody>{faults.map(([n, text]) => <tr key={n}><th scope="row" className="n">IDV({n})</th><td>{text}</td></tr>)}</tbody>
          </table>
          <p className="prose">If nothing is done, some faults push the plant to shut itself down: the reactor trips above 3,000 kPa or 175 °C, and on levels that run too high or too low in the reactor, separator or stripper.</p>
        </div>
      </section>

      <section aria-labelledby="a4" className="panel">
        <h2 id="a4" className="bar">Where the data comes from</h2>
        <div className="pad prose">
          <p><b>Each plant in the alarm list is a separate run</b> of the Tennessee Eastman process: its own copy of the plant, with its own history. The list is not one plant watched over time. Two plant codes are two different plants, and what the diagram and trends show for an alarm belongs to that run only. One plant can raise two alarms (medium when its signals first move away from normal, high if a shutdown limit comes close); those rows share a plant code.</p>
          <p><b>What a run is.</b> A run starts in normal operation. In a faulty run, the fault switches on at a set moment and stays on until the run ends. Some runs have no fault; they appear in the list only if they raise a false alarm. Samples reach the console one at a time, one every 3 minutes of plant time, the way a real plant would report. The console starts every run blind: it does not know whether or when a fault will start, carries nothing over from other runs, and sees only the samples received so far.</p>
          <p>The runs come from two sources, handled the same way.</p>
          <p><b>Simulated plants.</b> A simulator of the process runs here and streams its samples as they are computed, faster than real time. Many plants run side by side, and a fault can be switched on in any of them part way through.</p>
          <p><b>Recorded plants.</b> Runs from a public dataset of simulations (Rieth and others, 2017) are replayed sample by sample. The dataset has 500 runs for each fault and for normal operation; each test run lasts 48 hours and the fault starts after 8 hours. Because the fault behind each recorded run is known, these runs also show how often the alarms and the classifier are right.</p>
          <p><b>Plant codes</b> such as F363 name one run. They are scrambled on purpose, so the code never gives the fault away.</p>
          <p>The diagrams are drawn from the plant's original description and the simulator's code.</p>
        </div>
      </section>

      <section aria-labelledby="a5" className="panel">
        <h2 id="a5" className="bar">What the analysis can and cannot tell</h2>
        <div className="pad prose">
          <p><b>Live, on samples already received.</b> Each sample is checked as it arrives, so an alarm is raised as soon as the signals have moved away from normal. Plant time runs faster than the clock: at 100 times speed, a 48-hour run plays in about half an hour.</p>
          <p><b>It looks back, not forward.</b> The console does not forecast what the plant will do or when equipment will fail; it is not predictive maintenance. It compares recent samples with how the plant behaves in normal operation and reports what has already changed. The model analysis waits for 30 minutes of plant time after the alarm, then reads that stretch of the trends.</p>
          <p>A high alarm is the closest it comes to a warning: it fires when a signal has used up close to half its margin to a shutdown limit, before the plant trips. It still reads the current values, not a forecast.</p>
        </div>
      </section>

      <section aria-labelledby="a6" className="panel">
        <h2 id="a6" className="bar">Sources</h2>
        <ul className="pad sources">
          <li>Downs, J. J. and Vogel, E. F. (1993). A plant-wide industrial process control problem. Computers and Chemical Engineering 17(3), 245-255.</li>
          <li>Rieth, C. A., Amsel, B. D., Tran, R. and Cook, M. B. (2017). Additional Tennessee Eastman Process Simulation Data for Anomaly Detection Evaluation. Harvard Dataverse. <a href="https://doi.org/10.7910/DVN/6C3JR1">doi.org/10.7910/DVN/6C3JR1</a></li>
          <li>McAvoy, T. J. and Ye, N. (1994). Base control for the Tennessee Eastman problem. Computers and Chemical Engineering 18(5), 383-413.</li>
        </ul>
      </section>
    </main>
  );
}
