"""Separate literal qualitative source speech from row-calculated comparisons."""
import re
from pydantic import BaseModel,ConfigDict,Field,PrivateAttr,model_validator,model_serializer
from adaptive_document_agent.models.executive_brief import BriefQuote

from adaptive_document_agent.services.claim_facts import Fact, Role
from adaptive_document_agent.services.source_quotes import normalize_quote
from adaptive_document_agent.services.calendar_claims import bound_period_dates
from adaptive_document_agent.services.number_words import cardinal_claim_text

_CLAUSE=re.compile(r'(?:^|(?<=[.!?])\s+|(?<=[.!?]["”])\s+)'
    r'(?P<clause>(?P<scope>(?:(?:For|Within|During)\b[^.!?\n]{0,240}?,\s*)?)'
    r'[Tt]he source states:\s*["“](?P<quote>[^"“”\n]{20,1400})["”][.;]?)'
    r'(?=\s|$)')
_QUANTITY=re.compile(r'\d|[%％$€£¥]|人民币|美元|港元|欧元|百分之|百分点|基点|'
    r'\b(?:percent|percentage|USD|RMB|CNY|HKD|EUR|GBP|thousands?|millions?|billions?|'
    r'trillions?|basis\s+points?)\b',re.I)
_RATIO_DENOMINATOR = re.compile(r'\bas a percentage of\b', re.I)
_YEAR_SCOPE=re.compile(r'(?:19|20)\d{2}(?:\s*(?:to|and|,|;|[–-])\s*(?:19|20)\d{2})*',re.I)
_CARDINAL_WORDS=('zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|'
                 'thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|'
                 'twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred')
_LABEL_COMPOUND=re.compile(rf'\b(?:{_CARDINAL_WORDS})(?:-(?:{_CARDINAL_WORDS}))*-[a-z]+\b',re.I)
_IDENTIFIER=re.compile(r'(?<!\w)(?=[A-Za-z0-9-]*\d)[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*(?!\w)')
_CURRENCY_IDENTIFIER=re.compile(r'^(?:USD|RMB|CNY|HKD|EUR|GBP|JPY|AUD|CAD|CHF)-?\d',re.I)
_PERIOD_IDENTIFIER=re.compile(r'^(?:FY|Q[1-4]-?|H[12]-?)(?:19|20)\d{2}E?$',re.I)
_SOURCE_SENTENCE_START=re.compile(r'^(?:attributes?|describes?|notes?|states?|reports?|explains?|'
    r'indicates?|shows?|identifies?|records?|discloses?|clarifies?|confirms?|'
    r'emphasizes?|emphasises?|highlights?|mentions?|observes?|provides?|'
    r'specifies?|summarizes?|summarises?|sets\s+out)\b',re.I)
_REPORTING_VERB=(r'(?:attributes?|describes?|notes?|states?|reports?|explains?|indicates?|shows?|'
    r'identifies?|records?|discloses?|clarifies?|confirms?|emphasizes?|emphasises?|'
    r'highlights?|mentions?|observes?|provides?|specifies?|summarizes?|summarises?|sets\s+out)')
_SCOPED_SOURCE_ATTRIBUTION=re.compile(
    rf'^(?:For|Within|During)\s+[^.!?\n]{{1,220}},\s+the source\s+(?:{_REPORTING_VERB}|links?)\b',re.I)
_COMPANY_ATTRIBUTED_SENTENCE=re.compile(rf'^(?P<speaker>the company|it)\s+'
    rf'(?P<verb>{_REPORTING_VERB})\s+(?P<predicate>.+[.!?])$',re.I)
_EXPLICIT_SOURCE_SPEAKER=re.compile(
    rf"^(?:(?:the|an?|our|their|its)\s+(?:[\w’'-]+\s+){{1,8}}|management\s+)"
    rf"(?:{_REPORTING_VERB}|attributed|described|explained|noted|reported|stated|said|says?|found|finds?|saw|sees?|"
    r"consider(?:s|ed)?|believ(?:es?|ed)|judg(?:es?|ed)|assess(?:es|ed)?|conclud(?:es?|ed))\b", re.I)
_SOURCE_SENTENCE_BOUNDARY=re.compile(r'(?<=[.!?])\s+')
_AMBIGUOUS_QUOTING=re.compile(r'["“”‘]|(?<!\w)[\'’]')
_AMBIGUOUS_ABBREVIATION=re.compile(r'\b(?:e\.g|i\.e|etc|vs|approx|no|fig|dr|mr|mrs|ms|inc|ltd|co)\.',re.I)
_DECLARATIVE_PREDICATE=re.compile(r'\b(?:is|are|was|were|has|have|had|reported|stated|'
    r'indicated|covered|found|identified|observed|confirmed|assessed|monitored|cited|believed|'
    r'rose|fell|increased|decreased|reflected|used|said|says|considered|reviewed|concerns?)\b',re.I)
_AMBIGUOUS_SUBJECT=re.compile(r'^(?:it|they|this|that|these|those|he|she|which|the former|the latter)\b',re.I)
_SOURCE_CONTEXT_FIELDS={'scope','description','quote','continuation_quotes'}
_SOURCE_AXIS_CATEGORY=re.compile(rf'\b(?P<count>{_CARDINAL_WORDS})-axis\s+'
    r'(?P<noun>[A-Za-z]+(?:-[A-Za-z]+)*)\b',re.I)
_COORDINATED_AXIS_CATEGORIES=re.compile(rf'\b(?P<count>{_CARDINAL_WORDS})-axis'
    r'(?P<shared>\s+and\s+(?P<other>[A-Za-z]+(?:-[A-Za-z]+)*)\s+'
    r'(?P<noun>[A-Za-z]+(?:-[A-Za-z]+)*))\b',re.I)
_STANDARD_IDENTIFIER=re.compile(r'\b(?:IAS|IFRS|HKAS|HKFRS)\s+(?P<number>\d{1,2})\b',re.I)
_STANDARD_REFERENCE=re.compile(r'\b(?P<prefix>(?:under|in\s+accordance\s+with|pursuant\s+to|according\s+to|'
    r'as\s+required\s+by|complies\s+with)\s+)?(?P<code>(?:IAS|IFRS|HKAS|HKFRS)\s+\d{1,2})\b',re.I)
_STANDARD_VALUATION_TAIL=re.compile(r'^(?:\s+|\s*:\s*)(?:lower[- ]of[- ]cost|'
    r'lower\s+cost(?=\s*/\s*NRV\b)|net\s+realizable\s+value|(?:impairment\s+)?test(?:s|ing)?)\b',re.I)
_STANDARD_MEASUREMENT_BASIS=re.compile(r'^\s+measurement\s+at\s+(?:the\s+)?'
    r'(?P<basis>(?:lower\s+of\s+cost\s+and\s+)?net\s+reali[sz]able\s+value)\b',re.I)
_STANDARD_MEASURE_TAIL=re.compile(r'^\s*(?:years?|months?|weeks?|days?|hours?|units?|'
    r'thousands?|millions?|billions?|percent(?:age)?|basis\s+points?)\b',re.I)
_PROOF_PAGE_PREFIX=re.compile(r'^(?:p\.|page)\s*(?P<page>[1-9]\d*)\s*:\s*',re.I)


def _split_reported_sentence_groups(sentences, *, assessment_prose=False):
    """Keep complete direct statements in their original order and scope."""
    if (not _SOURCE_SENTENCE_START.match(sentences[0])
            or any(not re.match(r'[A-Z]',sentence) or sentence[-1] not in '.!?'
                   or not (_SOURCE_SENTENCE_START.match(sentence) or _DECLARATIVE_PREDICATE.search(sentence)
                           or assessment_prose and re.search(r'\b(?:tested|judged)\b', sentence, re.I))
                   for sentence in sentences)):
        return None
    units=[sentences[0]]
    for sentence in sentences[1:]:
        if _AMBIGUOUS_SUBJECT.match(sentence):
            units[-1]+=' '+sentence
        else:
            units.append(sentence)
    groups=[units[0]]
    for sentence in units[1:]:
        extended=groups[-1]+' '+sentence
        if len(extended)<=700:
            groups[-1]=extended
        else:
            groups.append(sentence if _SOURCE_SENTENCE_START.match(sentence)
                          else 'Reports the following. '+sentence)
    return groups if all(len(group)<=700 for group in groups) else None


def split_source_description(description, *, assessment_prose=False):
    """Split an overlong description at safe, complete sentence boundaries."""
    if _AMBIGUOUS_QUOTING.search(description) or _AMBIGUOUS_ABBREVIATION.search(description):
        return None
    sentences=[part.strip() for part in _SOURCE_SENTENCE_BOUNDARY.split(description.strip())]
    if len(sentences)<2 or any(not sentence or len(sentence)>700 for sentence in sentences):
        return None
    if all(_SOURCE_SENTENCE_START.match(sentence) for sentence in sentences):
        return sentences
    if _SCOPED_SOURCE_ATTRIBUTION.match(sentences[0]):
        # Preserve the complete scoped statement under the rendered attribution.
        sentences[0]='Reports the following. '+sentences[0]
    if groups:=_split_reported_sentence_groups(sentences, assessment_prose=assessment_prose):
        return groups
    # Repeat an explicitly established company subject at the split boundary.
    matched=[_COMPANY_ATTRIBUTED_SENTENCE.fullmatch(sentence) for sentence in sentences]
    if (not all(matched) or matched[0]['speaker'].casefold()!='the company'
            or any(re.search(r'\bit\b',match['predicate'],re.I) for match in matched)):
        return None
    groups=[f"Reports that the company {match['verb']} {match['predicate']}" for match in matched]
    return groups if all(len(group)<=700 for group in groups) else None


def split_chart_driver_sentences(text, limit):
    """Partition literal copy at attributed sentence starts, keeping dependent prose with its owner."""
    if _AMBIGUOUS_QUOTING.search(text) or _AMBIGUOUS_ABBREVIATION.search(text):
        return None
    sentences = _SOURCE_SENTENCE_BOUNDARY.split(text)
    if not _SOURCE_SENTENCE_START.match(sentences[0]):
        return None
    units = [sentences[0]]
    for sentence in sentences[1:]:
        if _SOURCE_SENTENCE_START.match(sentence):
            units.append(sentence)
        else:
            units[-1] += ' ' + sentence
    if any(len(unit) > limit or len(unit) < 10 for unit in units):
        return None
    chunks = [units[0]]
    for unit in units[1:]:
        if len(chunks[-1]) + len(unit) + 1 <= limit:
            chunks[-1] += ' ' + unit
        else:
            chunks.append(unit)
    return chunks if ' '.join(chunks) == text else None


def split_overlong_source_descriptions(items):
    """Keep each source scope and proof on every resulting description."""
    if not isinstance(items,list):
        return items
    expanded=[]
    changed=False
    for item in items:
        if not isinstance(item,dict) or set(item)-_SOURCE_CONTEXT_FIELDS:
            return items
        description=item.get('description')
        if not isinstance(description,str) or len(description)<=700:
            expanded.append(item)
            continue
        if not (split_sentences:=split_source_description(description)):
            return items
        for sentence in split_sentences:
            expanded.append({**item,'description':sentence})
        changed=True
    if not changed or len(expanded)>8:
        return items
    return expanded


def group_adjacent_source_context(items, *, max_items=8):
    """Free only the required slots by joining adjacent descriptions with identical evidence."""
    import json

    if not isinstance(items,list) or len(items)<=max_items:
        return items
    def owner(item):
        if (not isinstance(item,dict) or item.keys()-_SOURCE_CONTEXT_FIELDS
                or not isinstance(item.get('scope'),str) or not isinstance(item.get('quote'),dict)
                or not isinstance(item.get('description'),str) or len(item['description'])<10
                or not isinstance(item.get('continuation_quotes',[]),list)):
            return None
        return json.dumps([item['scope'],item['quote'],item.get('continuation_quotes',[])],
                          ensure_ascii=False,sort_keys=True)

    entries=[(item,owner(item)) for item in items]
    needed=len(entries)-max_items
    # First use joins that already fit a single description. If a longer
    # join is necessary, preserve it intact for the existing capacity request.
    for bounded in (True,False):
        joined=[]
        for item,key in entries:
            if needed and key is not None and joined and key==joined[-1][1]:
                prior=joined[-1][0]
                separator=' ' if prior['description'].rstrip().endswith(('.','!','?','。','！','？')) else '\n\n'
                description=prior['description']+separator+item['description']
                if not bounded or len(description)<=700:
                    joined[-1]=({**prior,'description':description},key)
                    needed-=1
                    continue
            joined.append((item,key))
        if not needed:
            return [item for item,_ in joined]
        entries=joined
    return items


class QualifiedSourceCopy(BaseModel):
    """Model-owned source meaning; no quantity or semantic approval is inferred."""
    model_config=ConfigDict(extra='forbid')
    # Local only. Recompile from original evidence after loading a selection.
    _source_fact: Fact | None = PrivateAttr(default=None)
    _display_topic: str | None = PrivateAttr(default=None)

    def operating_conditions(self, raw):
        fact = self._source_fact
        if not fact or not (bound := fact.operating):
            return ()
        if (raw != fact.text or self.description != raw or self.scope != bound.attributed_scope
                or not fact.rows or fact.relation != "reported_cause"):
            return ()
        time = bound.timing
        if not any(q.page == bound.sentence.page and normalize_quote(bound.sentence.text)
                   in normalize_quote(q.text) for q in self.proof_quotes):
            return ()
        return (Fact(Role.CONDITION, time.start, time.end, time.text,
                     (bound.source_time,), scope=bound.attributed_scope),)
    scope: str = Field(min_length=1,max_length=220,description=
        'Exact bound period labels (for example the supplied FY or interim labels) or '
        'the literal named source discussion scope. Never expand a supplied interim label '
        'to a months-ended date phrase unless the complete phrase occurs in this item’s '
        'own contiguous quote, including its paragraph opener. No leading For/In, direction or amount.')
    description: str = Field(min_length=10,max_length=700,description=
        'Faithful source-attributed qualitative effect and population, beginning with a verb '
        'such as describes. No amounts, rates, counts, calculated comparisons or attribution '
        'prefix. Preserve adverse context, directions, conditions and management attribution.')
    quote: BriefQuote = Field(description=
        'Complete contiguous literal original passage and physical source page supporting '
        'the meaning. Use continuation_quotes for further passages or page continuations; '
        'never join text from different pages in one quote. Each quote has at most 1800 '
        'characters. Numeric proof does not authorize a number in the visible description.')
    continuation_quotes: list[BriefQuote] = Field(default_factory=list,max_length=3,description=
        'Further literal proof for this same explanation, each with its own physical page. '
        'Split a long contiguous quotation at word boundaries without deleting any words. '
        'These proofs share the existing page evidence capacity and require literal binding.')

    @model_validator(mode='before')
    @classmethod
    def split_long_literal_proof(cls,values):
        if not isinstance(values,dict):return values
        original=values
        quote=values.get('quote')
        if isinstance(quote,dict) and 'continuation_quotes' in quote:
            nested=quote['continuation_quotes'];existing=values.get('continuation_quotes',[])
            if (not isinstance(nested,list) or not isinstance(existing,list)
                    or (existing and existing!=nested)):
                return values
            # Move only this exact typed field; defer validation until after
            # bounded literal splitting. Unknown fields still fail on the
            # ordinary BriefQuote validation below.
            quote={k:v for k,v in quote.items() if k!='continuation_quotes'}
            values={**values,'quote':quote,'continuation_quotes':nested}
        continuations=values.get('continuation_quotes',[])
        if not isinstance(continuations,list):return values

        def flatten_typed_continuation(raw):
            """Move only the typed nested continuation field, preserving list order."""
            if not isinstance(raw,dict) or 'continuation_quotes' not in raw:
                return [raw]
            nested=raw['continuation_quotes']
            # One typed nesting level is enough for transport repair. Deeper
            # structures remain invalid input instead of triggering an
            # unbounded recursive walk over model-owned JSON.
            if (not isinstance(nested,list) or len(nested)>2 or any(
                    isinstance(child,dict) and 'continuation_quotes' in child for child in nested)):
                return None
            parent={key:value for key,value in raw.items() if key!='continuation_quotes'}
            return [parent,*nested]

        flattened_continuations=[]
        for continuation in continuations:
            parts=flatten_typed_continuation(continuation)
            if parts is None:
                # Leave the malformed payload untouched for Pydantic's
                # ordinary strict validation; never discard malformed proof.
                return original
            flattened_continuations.extend(parts)
            if len(flattened_continuations)>3:
                return original
        flattening_changed=flattened_continuations!=continuations
        continuations=flattened_continuations
        from adaptive_document_agent.services.source_quotes import split_literal_quote

        def split_quote(raw):
            if isinstance(raw,BriefQuote):
                raw=raw.model_dump(mode='json')
            if (not isinstance(raw,dict) or not isinstance(raw.get('text'),str)
                    or len(raw['text'])<=1800):
                return [raw]
            return [{**raw,'text':part} for part in split_literal_quote(raw['text'])]

        primary=split_quote(quote)
        continuation_parts=[]
        for continuation in continuations:
            continuation_parts.extend(split_quote(continuation))
        if (len(primary)==1 and len(continuation_parts)==len(continuations)
                and not flattening_changed):
            return values
        if len(continuation_parts)+len(primary)-1>3:
            return original
        return {**values,'quote':primary[0], 'continuation_quotes':[
            *primary[1:],*continuation_parts]}

    @model_serializer(mode='wrap')
    def omit_empty_continuations(self,handler):
        values=handler(self)
        if not self.continuation_quotes:values.pop('continuation_quotes',None)
        return values

    @property
    def proof_quotes(self):
        return [self.quote,*self.continuation_quotes]

    @property
    def proof_text(self):
        # Keep separate passages distinct so numeric grammar cannot bridge a gap.
        return '\n\n[Separate literal source passage]\n\n'.join(q.text for q in self.proof_quotes)


def _description_without_owned_page_prefix(item):
    description=item.description.strip()
    match=_PROOF_PAGE_PREFIX.match(description)
    if match and any(str(quote.page)==match['page'] for quote in item.proof_quotes):
        body=description[match.end():]
        if len(body)>=10:
            return body
    return description


def qualified_source_scope(item):
    scope = re.sub(r'^(?:(?:For|In|During|Within)\s+)+','',item.scope.strip(),flags=re.I)
    topic = getattr(item, '_display_topic', None)
    if topic and item.description.startswith(topic + ' — '):
        return f'{scope} ({topic})'
    return scope


def _source_statement_forms(item):
    """Return publication wording and, if different, its previous rendered form."""
    scope=qualified_source_scope(item)
    description=_description_without_owned_page_prefix(item)
    prefix_removed=description!=item.description.strip()
    if topic := getattr(item, '_display_topic', None):
        description = description.removeprefix(topic + ' — ')
    description=description[:1].lower()+description[1:]
    if prefix_removed and not _SOURCE_SENTENCE_START.match(description):
        description='reports that '+description
    end='' if description.endswith(('.','!','?')) else '.'
    standard=f'For {scope}, the source {description}{end}'
    if not prefix_removed and _EXPLICIT_SOURCE_SPEAKER.match(description):
        return f'For {scope}, {description}{end}',standard
    return standard,None


def qualified_source_statement(item):
    """Use the description's explicit speaker, or supply the source as subject of a reporting verb."""
    return _source_statement_forms(item)[0]


def normalize_embedded_source_subjects(text,items,periods):
    """Recognize a complete stored statement from the previous renderer without changing its raw page."""
    if 'the source ' not in text:
        return text
    for item in items:
        current,legacy=_source_statement_forms(item)
        if legacy:
            previous=bound_period_dates(legacy,periods)
            if previous in text:
                pattern=r'(^|(?<=[.!?])\s+)'+re.escape(previous)+r'(?=\s|$)'
                text=re.sub(pattern,lambda m:m[1]+bound_period_dates(current,periods),text)
    return text


def source_context_scope_prefixes(items,periods):
    """Share only exactly rendered scopes across already separate source items."""
    return {bound_period_dates(qualified_source_statement(item),periods):
        (item.scope,bound_period_dates(f'For {qualified_source_scope(item)}, ',periods)) for item in items}


def source_context_paragraphs(parts, *, scope_prefixes=None, rendered_statements=None):
    """Pack adjacent statements into at most four audience paragraphs."""
    scoped=scope_prefixes or {}
    groups=[[part] for part in parts]
    while len(groups)>4:
        pairs=[(sum(map(len,left+right)),index) for index,(left,right) in enumerate(zip(groups,groups[1:]))
               if scoped.get(left[-1]) and scoped.get(left[-1])==scoped.get(right[0])]
        if not pairs:
            break
        _,index=min(pairs)
        groups[index:index+2]=[groups[index]+groups[index+1]]

    count=min(len(groups),4)
    paragraphs=[]
    for index in range(count):
        previous=None
        statements=[]
        for group in groups[index*len(groups)//count:(index+1)*len(groups)//count]:
            for statement in group:
                original=statement
                scope=scoped.get(statement)
                if scope and scope==previous and statement.startswith(scope[1]+'the source '):
                    statement='The source also '+statement[len(scope[1]+'the source '):]
                if rendered_statements is not None:
                    rendered_statements[original]=statement
                statements.append(statement)
                previous=scope
        paragraphs.append(' '.join(statements))
    return paragraphs


def _mask_source_axis_categories(text,proof):
    """Mask a worded axis count only when its adjacent product noun is literal."""
    if not proof:
        return text
    owned={}
    for match in _SOURCE_AXIS_CATEGORY.finditer(proof):
        count=match['count'].casefold()
        noun=match['noun'].casefold()
        owned.setdefault(count,set()).add(noun)

    def category_owned(count,noun):
        return any(noun==source or noun+'s'==source or source+'s'==noun
                   for source in owned.get(count,set()))

    def coordinated(match):
        noun=match['noun'].casefold()
        if not category_owned(match['count'].casefold(),noun):
            return match[0]
        other=match['other'].casefold()
        if other.endswith('-axis'):
            second_owned=category_owned(other.removesuffix('-axis'),noun)
        else:
            variants={noun,noun+'s',noun.removesuffix('s')}
            second_owned=any(re.search(r'(?<!\w)'+re.escape(other)+r'\s+'+re.escape(label)+r'(?![\w-])',
                                       proof,re.I) for label in variants)
        return ' '+match['shared'] if second_owned else match[0]

    def replace(match):
        return ' ' if category_owned(match['count'].casefold(),match['noun'].casefold()) else match[0]

    return _SOURCE_AXIS_CATEGORY.sub(replace,_COORDINATED_AXIS_CATEGORIES.sub(coordinated,text))


def _mask_source_standard_identifiers(text,proof):
    """Mask only an exact source-owned accounting-standard number in citation grammar."""
    if not proof:
        return text
    owned={' '.join(match[0].split()).casefold()
           for match in _STANDARD_IDENTIFIER.finditer(proof)}

    def replace(match):
        code=' '.join(match['code'].split()).casefold()
        tail=text[match.end():]
        basis=_STANDARD_MEASUREMENT_BASIS.match(tail)
        cited_basis=basis is not None and normalize_quote(basis['basis']) in normalize_quote(proof)
        if (code not in owned or _STANDARD_MEASURE_TAIL.match(tail)
                or not (match['prefix'] or _STANDARD_VALUATION_TAIL.match(tail) or cited_basis)):
            return match[0]
        return match[0][:match.start('code')-match.start()]+' '*len(match['code'])

    return _STANDARD_REFERENCE.sub(replace,text)


def observation_context_labels(rows):
    """Expose only the labels already bound to the provided observation rows."""
    labels=[]
    for row in rows:
        values=row if isinstance(row,dict) else row.model_dump()
        labels.append(values.get('metric_original',values.get('metric','')))
        for key in ('dimensions','category_dimensions','categories'):
            labels.extend(value for value in values.get(key,{}).values() if isinstance(value,str))
    return [label for label in labels if label]


def reported_source_components(text,quotes,*,periods=(),labels=(),declared=(),source_pages=(),
                               binding_feedback=None):
    """Separate source-owned qualitative context and exact method parameters.

    The caller must first bind every quote to its supplied original page. This
    function supplies neither a semantic verdict nor numeric evidence. The
    complete published context still needs independent full-source review.
    """
    periods=tuple(p for p in periods if p)
    sources=[normalize_quote(q.text) for q in quotes]
    def remaining_quantity(words):
        match = _QUANTITY.search(words)
        if match:
            return words[max(0, match.start()-24):match.end()+32].strip()

    def unbound_quantity(words,proof=None,*,scope=''):
        # Literal source conditions are not measured levels. Product/category
        # compounds must also occur in a bound row label; never infer a new
        # category. Standalone worded counts/rates retain the quantity guard.
        source=normalize_quote(proof).casefold() if proof is not None else ' '.join(sources).casefold()
        words=_IDENTIFIER.sub(lambda m:' ' if not _CURRENCY_IDENTIFIER.match(m[0])
            and not _PERIOD_IDENTIFIER.fullmatch(m[0]) and re.search(
            r'(?<!\w)'+re.escape(m[0])+r'(?!\w)',source,re.I) else m[0],words)
        from .source_context_periods import mask_source_horizons
        words=mask_source_horizons(words,source)
        if proof is not None:
            from adaptive_document_agent.services.calendar_claims import mask_scoped_month_days
            from adaptive_document_agent.services.calendar_claims import mask_scoped_year_ranges
            from .source_context_periods import mask_reporting_period_references
            words=mask_reporting_period_references(words,proof,scope,labels=labels)
            words=mask_scoped_month_days(words,scope,proof)
            words=mask_scoped_year_ranges(words,scope,proof)
            words=_mask_source_standard_identifiers(words,proof)
        # The words "as a percentage of" introduce a denominator, without
        # stating any magnitude. Check the entire remaining claim as usual.
        words = _RATIO_DENOMINATOR.sub('as a share of', words)
        if residual := remaining_quantity(words):
            return residual
        from adaptive_document_agent.services.source_duration_conditions import mask_worded_duration_conditions
        words=mask_worded_duration_conditions(words,source)
        labels_text=' '.join(labels).casefold()
        words=_LABEL_COMPOUND.sub(lambda m: ' ' if re.search(
            r'(?<!\w)'+re.escape(m[0])+r'(?!\w)',labels_text,re.I) else m[0],words)
        # A spelled axis count can be a literal product-category modifier.
        # Bind only the exact hyphenated count and adjacent noun to this item's
        # own proof; this does not authorize a measured count or model number.
        if proof is not None:
            words=_mask_source_axis_categories(words,proof)
            # Only a literal adjective and its following noun(s) in this citation.
            def literal_adjective(match):
                phrase = re.escape(' '.join(match[0].split()))
                return match['noun'] if re.search(r'(?<!\w)' + phrase + r'(?!\w)', source, re.I) else match[0]
            words=re.sub(r'\bone-off(?P<noun>\s+[a-z]+(?:\s+[a-z]+)?\b)',
                         literal_adjective, words, flags=re.I)
        # “One of the/these/those …” is a qualitative partitive idiom, not a
        # count claim. Keep explicit following counts (e.g. “one of two”) intact.
        cardinal_text=re.sub(r'\bone\s+of(?=\s+(?:the|these|those)\b)',
                             'a member of',words,flags=re.I)
        return remaining_quantity(cardinal_claim_text(cardinal_text))
    from adaptive_document_agent.validation.claim_validator import _ALL_DIRECTIONAL_WORDS
    def scope_is_literal(scope_text,proof=None,proof_quotes=()):
        if proof is not None:
            from .source_context_periods import mask_source_periods,mask_source_horizons
            # An independently quoted uppercase identifier can contain digits without
            # being an amount or period. Preserve the visible name and its literal proof.
            scope_text = re.sub(r'(?<![\w-])[A-Z]{2,}-\d+(?![\w-])',
                lambda m: ' ' if not _CURRENCY_IDENTIFIER.match(m[0])
                and not _PERIOD_IDENTIFIER.fullmatch(m[0].replace('-', ''))
                and re.search(r'(?<![\w-])' + re.escape(m[0]) + r'(?![\w-])', proof)
                else m[0], scope_text)
            scope_text=mask_source_horizons(mask_source_periods(
                scope_text,proof,scope=True,periods=periods),proof)
        scope=bound_period_dates(scope_text,periods,mask=True)
        if scope is None:
            return False
        for period in sorted(set(periods),key=len,reverse=True):
            scope=re.sub(r'(?<!\w)'+re.escape(period)+r'(?!\w)',' ',scope,flags=re.I)
        literal_scope=scope_text.strip().rstrip(',').strip()
        # A two-sided line item names the measure without asserting a direction.
        # Require the whole label in both the selected row and this citation.
        if proof and literal_scope.casefold() in {normalize_quote(label).casefold() for label in labels}:
            if (re.fullmatch(r'(?:increase|decrease) in [a-z]+(?:[ -][a-z]+)*', literal_scope, re.I)
                    and not _QUANTITY.search(cardinal_claim_text(literal_scope))):
                from .cited_table_coordinates import cited_row_label
                if cited_row_label(literal_scope, proof_quotes, source_pages):
                    return True
            neutral = re.sub(r'\b(?:increase/\(decrease\)|decrease/\(increase\))(?=\s|$)',
                             'movement', literal_scope, flags=re.I)
            if (neutral != literal_scope and not _QUANTITY.search(cardinal_claim_text(neutral))
                    and not any(re.search(r'\b'+re.escape(word)+r'\b', neutral, re.I)
                                for word in _ALL_DIRECTIONAL_WORDS)):
                label = re.compile(r'(?<!\w)' + re.escape(literal_scope) + r'(?!\w)', re.I)
                if label.search(normalize_quote(proof)):
                    return True
                for left, right in zip(proof_quotes, proof_quotes[1:]):
                    if left.page == right.page:
                        pair = normalize_quote(left.text + ' ' + right.text)
                        if label.search(pair) and any(p.page_number == left.page
                                and pair in normalize_quote(p.text) for p in source_pages):
                            return True
        literal_scope=re.sub(r'^(?:For|Within|During)\s+','',literal_scope)
        if _YEAR_SCOPE.fullmatch(literal_scope):
            # A bare reported discussion year is metadata, not an invented FY
            # or a counted noun. Never accept "2024 devices" through this path.
            known={year for period in periods for year in re.findall(r'(?:19|20)\d{2}',period)}
            return set(re.findall(r'(?:19|20)\d{2}',literal_scope))<=known
        scope = _RATIO_DENOMINATOR.sub('as a share of', scope)
        # A source can name the measure as "growth of our revenue" while its
        # scope label reads "Revenue growth". Bind that noun phrase only. A
        # new direction, period, or magnitude cannot use this equivalence.
        if proof:
            noun = re.fullmatch(r'([a-z]+(?:[ -][a-z]+){0,3}) (growth|change)', scope.strip(), re.I)
            if noun and not _QUANTITY.search(cardinal_claim_text(noun[1])) and not any(
                    w in _ALL_DIRECTIONAL_WORDS for w in noun[1].lower().split()):
                subject, measure = map(re.escape, noun.groups())
                if re.search(rf'\b(?:{subject} {measure}|{measure} (?:of|in) (?:our |the )?{subject})\b',
                             normalize_quote(proof), re.I):
                    return True
        return not _QUANTITY.search(scope) and not any(re.search(
            r'\b'+re.escape(word)+r'\b',scope,re.I) for word in _ALL_DIRECTIONAL_WORDS)
    matches=[m for m in _CLAUSE.finditer(text) if unbound_quantity(m['quote']) is None
             and scope_is_literal(m['scope'])
             and any(normalize_quote(m['quote']) in source for source in sources)]
    spans=[(m.start('clause'),m.end('clause'),m['clause']) for m in matches]
    from adaptive_document_agent.services.component_membership import membership_conditions
    declared = tuple(declared)
    accepted = set()
    for index, item in enumerate(declared):
        current,legacy=_source_statement_forms(item)
        statement=bound_period_dates(current,periods)
        from .source_context_periods import mask_source_periods
        from .source_table_windows import mask_cited_table_windows
        from adaptive_document_agent.services.claim_facts import validation_view
        from adaptive_document_agent.services.source_condition_facts import source_conditions
        raw = _description_without_owned_page_prefix(item)
        conditions = (source_conditions(raw, item.proof_quotes) + item.operating_conditions(raw)
                      + membership_conditions(declared, index, raw, accepted=accepted))
        description = validation_view(raw, conditions, Role.CONDITION)
        description = mask_cited_table_windows(description, item.proof_quotes, source_pages)
        # Match the full literal parameter before the date is normalized or masked.
        from adaptive_document_agent.services.source_day_count import (
            literal_day_count_conventions, mask_day_count_conventions)
        description = mask_day_count_conventions(description, literal_day_count_conventions(item.proof_text))
        from adaptive_document_agent.services.source_duration_conditions import mask_literal_term_ranges, mask_literal_timing
        description = mask_literal_timing(description, item.proof_quotes)
        description = mask_literal_term_ranges(description, item.proof_quotes)
        description=bound_period_dates(mask_source_periods(description,
            item.proof_text,periods=periods),periods,mask=True)
        if description is not None:
            for period in sorted(set(periods),key=len,reverse=True):
                description=re.sub(r'(?<!\w)'+re.escape(period)+r'(?!\w)',' ',description,flags=re.I)
        residual = unbound_quantity(description,item.proof_text,scope=item.scope) if description is not None else None
        scope_ok = scope_is_literal(re.sub(r'^(?:(?:For|In|During|Within)\s+)+','',
            mask_cited_table_windows(item.scope.strip(),item.proof_quotes,source_pages), flags=re.I),
            item.proof_text, item.proof_quotes)
        proofs_ok = all(any(q.page == proof.page and normalize_quote(proof.text) in normalize_quote(q.text)
                            for q in quotes) for proof in item.proof_quotes)
        if statement is None or description is None or residual or not scope_ok or not proofs_ok:
            if binding_feedback is not None:
                problems = {}
                if description is None or statement is None:
                    problems['calendar_binding'] = 'Use the exact source-owned date or reporting label.'
                if residual:
                    problems['unbound_quantity_in_description'] = residual
                    if conditions:
                        problems['bound_conditions'] = [fact.record() for fact in conditions]
                    from .source_context_periods import description_period_feedback
                    problems.update(description_period_feedback(item.description, periods, item.proof_text))
                if not scope_ok:
                    problems['invalid_scope'] = 'Use a neutral topic or exact bound period labels.'
                if not proofs_ok:
                    problems['unbound_proof'] = 'Select complete literal passages from the cited page.'
                binding_feedback[statement] = problems
            continue
        variants=[statement, bound_period_dates(legacy,periods)] if legacy else [statement]
        for variant in variants:
            pattern=r'(?:^|(?<=\n)|(?<=[.!?])\s+)(?P<clause>'+re.escape(variant)+r')(?=\s|$)'
            for match in re.finditer(pattern, text):
                spans.append((match.start('clause'), match.end('clause'), statement))
                accepted.add(index)
    spans=sorted(set(spans))
    if not spans:
        return text,[]
    main=text
    for start,end,_ in reversed(spans):
        main=main[:start]+main[end:]
    main=' '.join(main.split())
    if not main:
        return text,[]  # A source quote cannot replace the whole analytical page.
    return main,[value for _,_,value in spans]
