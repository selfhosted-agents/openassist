/* Today: a page the product wrote, from reads that already exist. The date, the greeting by the hour and the
 * lede; the ask box, whose send opens a new chat; the strip of goals and ideas; Needs you (the cards and the plugins that wait on the owner), what memory changed in the night (the digest, with
 * its Undo), what the night left (a task's words, the analyst's critical finding), the spaces, and one quiet line for the day (its calls, what left the network, the spend
 * against the cap, and the memory changes when no digest card says them). With nothing connected it is the clean start instead: what works with no plugin, under whatever waits (Needs you, drawn only when it has rows), the digest and what the night left, when there are any.
 * Nothing here is authored: every sentence comes from a read through `words.ts`, and a section whose read fails says
 * so while the others draw. */
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { useBackgroundResults } from "../../kernel/lib/backgroundResults";
import { AUTO_MODEL } from "../../kernel/lib/modelchoice";
import { needsYou, useAnswered } from "../../kernel/lib/needsyou";
import { AskBox } from "../../kernel/ui/AskBox";
import { ModelMenu } from "../../kernel/ui/ModelMenu";
import { ServiceBanner } from "../../kernel/ui/ServiceBanner";
import { DigestCard } from "./DigestCard";
import { Head } from "./Head";
import { Needs } from "./Needs";
import { NewSkills } from "./NewSkills";
import { SkillSwitches } from "../../kernel/ui/SkillSwitches";
import { Nothing } from "./Nothing";
import { Quiet } from "./Quiet";
import { Results } from "./Results";
import { Slept } from "./Slept";
import { Strip } from "./Strip";
import { SpacesList } from "./SpacesList";
import { useDigest, useTodayReads } from "./reads";
import { ASK, byDay, dateLine, greeting, lede, MY_SKILLS, nightOf, nothingConnected, PATH, waitingCount } from "./words";

export default function Today() {
  const r = useTodayReads();
  const digest = useDigest(r.digest);
  /* What a task a chat handed off came back with, while its chat was not on screen. */
  const results = useBackgroundResults();
  const answered = useAnswered();
  const go = useNavigate();
  const now = Date.now();
  /* Nothing connected: the prototype draws its clean start and no quiet line, a stack with nothing in it has no day to sum up. */
  const empty = nothingConnected(r.plugins.error ? null : r.plugins.data, r.spaces.error ? null : r.spaces.data);
  /* THE MODEL THIS MESSAGE GOES TO, picked in the box's menu: it rides to the new chat with the words and is pinned there (the chat's own pick, saved per chat). */
  const [model, setModel] = useState(AUTO_MODEL);
  const ask = (text: string) => go(PATH.chat, { state: { send: text, ...(model === AUTO_MODEL ? {} : { model }) } });
  /* THE NIGHT'S CARDS ARE COUNTED FROM THE SENTINEL'S FILES (`/parked`), and drawn under Parked for you: the queue's rows for them are left out of
     Needs you, so no card is counted or drawn twice. A parked read that failed leaves them in Needs you and out of the lede, so none disappears
     and none is counted twice. */
  const night = nightOf(r.parked.error ? null : r.parked.data);
  const parkedN = waitingCount(night);
  const days = (night?.readable ? byDay(night.cards.filter((card) => card.approval_id != null), now) : []).map((day) => ({ day: day.day, ago: day.ago, n: day.cards.length }));
  const parkedOut = r.approvals.data && parkedN !== null ? r.approvals.data.filter((row) => !row.parked) : r.approvals.data;
  /* A CARD THIS TAB ANSWERED IS NOT WAITED ON, here as in the lede, the badge and the mark (`useAnswered`): the approvals read still names it until the stream moves. */
  const rows = parkedOut && answered.size ? parkedOut.filter((row) => !answered.has(row.id)) : parkedOut;
  const needing = { ...r.approvals, data: rows };
  const stuck = Array.isArray(r.paused.data) ? r.paused.data : [];
  const plans = Array.isArray(r.plans.data) ? r.plans.data : [];
  const needsYouSection = <Needs approvals={needing} plugins={r.plugins} now={now} parked={parkedN ?? 0} stuck={stuck} plans={plans} />;
  const sleptSection = <Slept analyst={r.analyst} briefs={r.briefs} parked={r.parked} approvals={r.approvals} plugins={r.plugins} now={now} />;
  const digestCard = <DigestCard read={r.digest} shown={digest.shown} close={digest.close} />;
  /* THE SHELL'S OWN NUMBER (`lib/needsyou`): the rail's badge says the same figure from the same rule. */
  const waiting = needsYou({ approvals: r.approvals.data, paused: r.paused.data, plans: r.plans.data, parked: r.parked.error ? null : r.parked.data, parkedFailed: r.parked.error !== null, plugins: r.plugins.data,
                            held: answered });
  return (
    <div className="mx-auto w-full max-w-3xl pb-16">
      <Head date={dateLine(now)} greeting={greeting(now, r.account.data?.username)} lede={lede(waiting, empty, parkedN ?? 0, days)} />
      {/* A PART OF THE PRODUCT THAT IS NOT ANSWERING, said above the ask box that would hand it a message. */}
      <ServiceBanner />
      {/* A send is the deliberate act: it carries the words to a new chat, which sends them as a typed message does. */}
      <AskBox label={ASK.label} placeholder={ASK.placeholder} sendLabel={ASK.send} tools={<ModelMenu value={model} onChange={setModel} models={r.models.data?.data ?? []} chain={r.chain.data} />}
        onSend={ask} />
      {/* THE CLEAN START draws Needs you for whatever it holds: a row in hand, or a read that failed, whether or not the other reads that make the lede's number have answered. */}
      {empty ? <>{waiting || rows?.length || r.approvals.error ? needsYouSection : null}{digestCard}{sleptSection}<Nothing ask={ask} /></> : (
        <>
          <Strip strip={r.strip} now={now} />
          {needsYouSection}
          {digestCard}
          {sleptSection}
          <Results results={results} now={now} />
          <NewSkills />
          <SkillSwitches source={MY_SKILLS.source} title={MY_SKILLS.title} blurb={MY_SKILLS.blurb} id={MY_SKILLS.anchor} />
          <SpacesList spaces={r.spaces} plugins={r.plugins} />
          <Quiet ran={r.ran} ledger={r.ledger} levers={r.levers} changes={r.changes} carded={r.digest.data !== null || r.digest.error !== null ? digest.shown !== null : null} />
        </>
      )}
    </div>
  );
}
